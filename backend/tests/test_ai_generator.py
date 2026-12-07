"""Tests for AIGenerator: does it call CourseSearchTool correctly and use the result?"""

from unittest.mock import MagicMock, call

import pytest

from ai_generator import AIGenerator
from config import config
from conftest import (
    FIXTURE_COURSE_LINK,
    FIXTURE_COURSE_TITLE,
    fake_response,
    text_block,
    tool_use_block,
)
from search_tools import CourseOutlineTool, CourseSearchTool, ToolManager


@pytest.fixture
def generator():
    gen = AIGenerator(api_key="test-key", model="test-model")
    gen.client = MagicMock()
    return gen


@pytest.fixture
def search_tool_defs():
    return [CourseSearchTool(MagicMock()).get_tool_definition()]


def calls(gen):
    return [c.kwargs for c in gen.client.messages.create.call_args_list]


# ---------------------------------------------------------------------------
# Direct answers (no tool use)
# ---------------------------------------------------------------------------


def test_direct_answer_returns_text_and_offers_tools(
    generator, search_tool_defs, make_text_response
):
    generator.client.messages.create.return_value = make_text_response("Paris.")
    out = generator.generate_response(
        "Capital of France?", tools=search_tool_defs, tool_manager=MagicMock()
    )

    assert out == "Paris."
    (first,) = calls(generator)
    assert first["tools"] == search_tool_defs
    assert first["tool_choice"] == {"type": "auto"}
    assert first["messages"] == [{"role": "user", "content": "Capital of France?"}]
    assert first["system"] == AIGenerator.SYSTEM_PROMPT
    assert first["model"] == "test-model"


def test_history_is_appended_to_system_prompt(generator, make_text_response):
    generator.client.messages.create.return_value = make_text_response("ok")
    generator.generate_response("q", conversation_history="User: hi\nAssistant: hello")
    system = calls(generator)[0]["system"]
    assert system.startswith(AIGenerator.SYSTEM_PROMPT)
    assert system.endswith("Previous conversation:\nUser: hi\nAssistant: hello")


def test_no_tools_means_no_tool_params(generator, make_text_response):
    generator.client.messages.create.return_value = make_text_response("ok")
    generator.generate_response("q")
    assert "tools" not in calls(generator)[0]
    assert "tool_choice" not in calls(generator)[0]


# ---------------------------------------------------------------------------
# Tool use: search_course_content
# ---------------------------------------------------------------------------


def test_tool_use_executes_search_tool_with_model_input(
    generator, search_tool_defs, make_tool_use_response, make_text_response
):
    tool_input = {"query": "what is MCP", "course_name": "MCP", "lesson_number": 1}
    first = make_tool_use_response(
        tool_input=tool_input, block_id="toolu_abc", preamble="Let me search."
    )
    generator.client.messages.create.side_effect = [
        first,
        make_text_response("MCP is a protocol."),
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = (
        "[MCP - Lesson 1]\nMCP connects apps to context."
    )

    out = generator.generate_response(
        "What is MCP?", tools=search_tool_defs, tool_manager=manager
    )

    assert out == "MCP is a protocol."
    manager.execute_tool.assert_called_once_with("search_course_content", **tool_input)

    first_call, second_call = calls(generator)
    msgs = second_call["messages"]
    assert msgs[0] == {"role": "user", "content": "What is MCP?"}
    assert msgs[1] == {"role": "assistant", "content": first.content}
    assert msgs[2] == {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_abc",
                "content": "[MCP - Lesson 1]\nMCP connects apps to context.",
            }
        ],
    }
    assert second_call["system"] == first_call["system"]
    # Round 2 may use tools again
    assert second_call["tools"] == search_tool_defs
    # The first call's messages list must not be mutated by the follow-up
    assert len(first_call["messages"]) == 1


def test_tool_use_without_tool_manager_does_not_execute(
    generator, make_tool_use_response
):
    generator.client.messages.create.return_value = make_tool_use_response(
        preamble="Searching"
    )
    # No tool_manager: falls back to the first block's text
    assert generator.generate_response("q", tools=[{"name": "x"}]) == "Searching"


def test_real_tool_manager_feeds_search_results_to_claude(
    generator, temp_store, make_tool_use_response, make_text_response
):
    manager = ToolManager()
    search = CourseSearchTool(temp_store)
    manager.register_tool(search)
    manager.register_tool(CourseOutlineTool(temp_store))

    generator.client.messages.create.side_effect = [
        make_tool_use_response(
            tool_input={"query": "cosine similarity", "course_name": "Fixture"}
        ),
        make_text_response("Cosine similarity compares embeddings."),
    ]
    out = generator.generate_response(
        "What is cosine similarity?",
        tools=manager.get_tool_definitions(),
        tool_manager=manager,
    )

    assert out == "Cosine similarity compares embeddings."
    tool_result = calls(generator)[1]["messages"][2]["content"][0]
    assert "Cosine similarity" in tool_result["content"]
    assert FIXTURE_COURSE_TITLE in tool_result["content"]
    assert manager.get_last_sources() == search.last_sources != []


# ---------------------------------------------------------------------------
# Robustness: failures that would surface as HTTP 500 / "Query failed"
# ---------------------------------------------------------------------------


def test_empty_final_response_does_not_raise(generator, make_tool_use_response):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(),
        fake_response([], "end_turn"),  # Claude can end a turn with no content blocks
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = "some results"
    out = generator.generate_response("q", tools=[{"name": "x"}], tool_manager=manager)
    assert isinstance(out, str)


def test_final_response_text_after_non_text_block(generator, make_tool_use_response):
    """The answer must be read from the text block, not blindly from content[0]."""
    generator.client.messages.create.side_effect = [
        make_tool_use_response(),
        fake_response(
            [
                tool_use_block("search_course_content", {"query": "x"}, "toolu_2"),
                text_block("Final answer."),
            ],
            "end_turn",
        ),
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = "r"
    assert (
        generator.generate_response("q", tools=[{"name": "x"}], tool_manager=manager)
        == "Final answer."
    )


def test_tool_exception_is_reported_to_claude_not_raised(
    generator, make_tool_use_response, make_text_response
):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(),
        make_text_response("Sorry, search failed."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = RuntimeError("chroma is down")

    out = generator.generate_response("q", tools=[{"name": "x"}], tool_manager=manager)

    assert out == "Sorry, search failed."
    assert len(calls(generator)) == 2
    # A failed tool ends tool use: Claude must answer, not try again
    assert "tools" not in calls(generator)[1]
    result = calls(generator)[1]["messages"][2]["content"][0]
    assert result["is_error"] is True
    assert "chroma is down" in result["content"]


def test_wrong_argument_name_from_model_does_not_raise(
    generator, temp_store, make_tool_use_response, make_text_response
):
    """Claude may pass the outline tool's `course_title` to search_course_content."""
    manager = ToolManager()
    manager.register_tool(CourseSearchTool(temp_store))
    manager.register_tool(CourseOutlineTool(temp_store))
    generator.client.messages.create.side_effect = [
        make_tool_use_response(
            tool_input={"query": "embeddings", "course_title": "Fixture"}
        ),
        make_text_response("answer"),
    ]
    out = generator.generate_response(
        "q", tools=manager.get_tool_definitions(), tool_manager=manager
    )
    assert out == "answer"


# ---------------------------------------------------------------------------
# Sequential tool calling: up to 2 rounds per query
# ---------------------------------------------------------------------------


def tool_results_in(call_kwargs):
    """The tool_result blocks sent in a call's last (user) message."""
    return call_kwargs["messages"][-1]["content"]


@pytest.fixture
def all_tool_defs():
    store = MagicMock()
    return [
        CourseSearchTool(store).get_tool_definition(),
        CourseOutlineTool(store).get_tool_definition(),
    ]


def test_two_sequential_rounds_outline_then_search(
    generator, all_tool_defs, make_tool_use_response, make_text_response
):
    r1 = make_tool_use_response("get_course_outline", {"course_title": "X"}, "toolu_1")
    r2 = make_tool_use_response(
        "search_course_content", {"query": "Prompt caching"}, "toolu_2"
    )
    generator.client.messages.create.side_effect = [
        r1,
        r2,
        make_text_response("Course Y covers it."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = [
        "Lesson 4: Prompt caching",
        "[Course Y - Lesson 2]\ncaching",
    ]

    out = generator.generate_response(
        "Find a course on the same topic as lesson 4 of course X",
        conversation_history="User: hi\nAssistant: hello",
        tools=all_tool_defs,
        tool_manager=manager,
    )

    assert out == "Course Y covers it."
    assert manager.execute_tool.call_args_list == [
        call("get_course_outline", course_title="X"),
        call("search_course_content", query="Prompt caching"),
    ]
    c1, c2, c3 = calls(generator)
    # Rounds 1 and 2 offer tools; the final answer call (after the round limit) does not
    assert c1["tools"] == c2["tools"] == all_tool_defs
    assert "tools" not in c3 and "tool_choice" not in c3
    # Context grows each round and is never mutated after being sent
    assert [len(c["messages"]) for c in (c1, c2, c3)] == [1, 3, 5]
    assert c2["messages"][1] == {"role": "assistant", "content": r1.content}
    assert tool_results_in(c2) == [
        {
            "type": "tool_result",
            "tool_use_id": "toolu_1",
            "content": "Lesson 4: Prompt caching",
        }
    ]
    assert c3["messages"][:3] == c2["messages"]
    assert c3["messages"][3] == {"role": "assistant", "content": r2.content}
    assert tool_results_in(c3) == [
        {
            "type": "tool_result",
            "tool_use_id": "toolu_2",
            "content": "[Course Y - Lesson 2]\ncaching",
        }
    ]
    # Conversation history stays in the system prompt on every call
    assert c1["system"] == c2["system"] == c3["system"]
    assert c1["system"].endswith("Assistant: hello")


def test_second_round_answer_ends_without_extra_call(
    generator, all_tool_defs, make_tool_use_response, make_text_response
):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(block_id="toolu_1"),
        make_text_response("Done after one search."),
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = "results"

    out = generator.generate_response("q", tools=all_tool_defs, tool_manager=manager)

    assert out == "Done after one search."
    assert len(calls(generator)) == 2
    manager.execute_tool.assert_called_once()


def test_round_limit_enforced_when_model_keeps_requesting_tools(
    generator, all_tool_defs, make_tool_use_response
):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(block_id="toolu_1"),
        make_tool_use_response(block_id="toolu_2"),
        make_tool_use_response(block_id="toolu_3", preamble="Here is what I found."),
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = "results"

    out = generator.generate_response("q", tools=all_tool_defs, tool_manager=manager)

    assert out == "Here is what I found."
    assert len(calls(generator)) == 3
    assert manager.execute_tool.call_count == 2


def test_tool_failure_in_round_one_skips_round_two(
    generator, all_tool_defs, make_tool_use_response, make_text_response
):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(block_id="toolu_1"),
        make_text_response("The search is unavailable."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = RuntimeError("chroma is down")

    out = generator.generate_response("q", tools=all_tool_defs, tool_manager=manager)

    assert out == "The search is unavailable."
    _, c2 = calls(generator)
    assert "tools" not in c2
    (result,) = tool_results_in(c2)
    assert result["tool_use_id"] == "toolu_1"
    assert result["is_error"] is True
    manager.execute_tool.assert_called_once()


def test_tool_failure_in_round_two_reports_error_and_answers(
    generator, all_tool_defs, make_tool_use_response, make_text_response
):
    generator.client.messages.create.side_effect = [
        make_tool_use_response("get_course_outline", {"course_title": "X"}, "toolu_1"),
        make_tool_use_response(block_id="toolu_2"),
        make_text_response("Partial answer."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = ["outline", RuntimeError("chroma is down")]

    out = generator.generate_response("q", tools=all_tool_defs, tool_manager=manager)

    assert out == "Partial answer."
    c3 = calls(generator)[2]
    assert "tools" not in c3
    (result,) = tool_results_in(c3)
    assert result["tool_use_id"] == "toolu_2"
    assert result["is_error"] is True
    assert "chroma is down" in result["content"]


def test_no_results_string_is_not_a_failure(
    generator, all_tool_defs, make_tool_use_response, make_text_response
):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(block_id="toolu_1"),
        make_tool_use_response(
            tool_input={"query": "better query"}, block_id="toolu_2"
        ),
        make_text_response("Found it."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = ["No relevant content found.", "results"]

    out = generator.generate_response("q", tools=all_tool_defs, tool_manager=manager)

    assert out == "Found it."
    # Claude was allowed to retry in round 2
    assert calls(generator)[1]["tools"] == all_tool_defs
    assert manager.execute_tool.call_count == 2


def test_every_tool_block_in_a_round_gets_a_result(
    generator, all_tool_defs, make_text_response
):
    generator.client.messages.create.side_effect = [
        fake_response(
            [
                tool_use_block("get_course_outline", {"course_title": "A"}, "toolu_a"),
                tool_use_block("get_course_outline", {"course_title": "B"}, "toolu_b"),
            ],
            "tool_use",
        ),
        make_text_response("Comparison."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = [RuntimeError("boom"), "outline B"]

    out = generator.generate_response(
        "Compare A and B", tools=all_tool_defs, tool_manager=manager
    )

    assert out == "Comparison."
    assert manager.execute_tool.call_count == 2
    results = tool_results_in(calls(generator)[1])
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b"]
    assert results[0]["is_error"] is True
    assert results[1]["content"] == "outline B"


def test_max_tool_rounds_is_configurable(make_tool_use_response, make_text_response):
    gen = AIGenerator(api_key="test-key", model="test-model", max_tool_rounds=1)
    gen.client = MagicMock()
    gen.client.messages.create.side_effect = [
        make_tool_use_response(),
        make_text_response("ok"),
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = "results"

    assert (
        gen.generate_response("q", tools=[{"name": "x"}], tool_manager=manager) == "ok"
    )
    assert "tools" not in calls(gen)[1]


def test_real_manager_two_rounds_combines_sources(
    generator, temp_store, make_tool_use_response, make_text_response
):
    manager = ToolManager()
    manager.register_tool(CourseSearchTool(temp_store))
    manager.register_tool(CourseOutlineTool(temp_store))
    generator.client.messages.create.side_effect = [
        make_tool_use_response(
            "get_course_outline", {"course_title": "Fixture"}, "toolu_1"
        ),
        make_tool_use_response(
            "search_course_content",
            {
                "query": "metadata filtering where clause",
                "course_name": "Fixture",
                "lesson_number": 2,
            },
            "toolu_2",
        ),
        make_text_response("Lesson 2 covers where clauses."),
    ]

    out = generator.generate_response(
        "What does lesson 2 of the Fixture course say?",
        tools=manager.get_tool_definitions(),
        tool_manager=manager,
    )

    assert out == "Lesson 2 covers where clauses."
    c2, c3 = calls(generator)[1:]
    assert "Lesson 2: Metadata Filtering" in tool_results_in(c2)[0]["content"]
    assert "where clause" in tool_results_in(c3)[0]["content"]
    sources = manager.get_last_sources()
    assert sources[0] == {
        "text": FIXTURE_COURSE_TITLE,
        "url": FIXTURE_COURSE_LINK,
        "course_title": FIXTURE_COURSE_TITLE,
        "lesson_number": None,
    }
    assert len(sources) > 1
    assert {s["lesson_number"] for s in sources[1:]} == {2}


# ---------------------------------------------------------------------------
# Live: the real Anthropic API with the configured model
# ---------------------------------------------------------------------------


@pytest.mark.live
def test_live_generator_calls_search_tool(temp_store):
    manager = ToolManager()
    search = CourseSearchTool(temp_store)
    manager.register_tool(search)
    manager.register_tool(CourseOutlineTool(temp_store))
    gen = AIGenerator(config.ANTHROPIC_API_KEY, config.ANTHROPIC_MODEL)

    out = gen.generate_response(
        "Answer this question about course materials: In the Fixture course, "
        "what does lesson 1 say about cosine similarity?",
        tools=manager.get_tool_definitions(),
        tool_manager=manager,
    )

    assert out.strip()
    assert search.last_sources, "Claude answered without calling search_course_content"


@pytest.mark.live
def test_live_multi_step_question_answers_with_sources(temp_store):
    manager = ToolManager()
    manager.register_tool(CourseSearchTool(temp_store))
    manager.register_tool(CourseOutlineTool(temp_store))
    gen = AIGenerator(
        config.ANTHROPIC_API_KEY, config.ANTHROPIC_MODEL, config.MAX_TOOL_ROUNDS
    )

    out = gen.generate_response(
        "Answer this question about course materials: what does the last lesson of the "
        "Fixture course say about its topic?",
        tools=manager.get_tool_definitions(),
        tool_manager=manager,
    )

    # The model decides how many rounds to use; only check it answered from the tools
    assert out.strip()
    assert manager.get_last_sources()
