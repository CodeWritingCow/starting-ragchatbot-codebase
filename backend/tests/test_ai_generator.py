"""Tests for AIGenerator: does it call CourseSearchTool correctly and use the result?"""
from unittest.mock import MagicMock

import pytest

from ai_generator import AIGenerator
from config import config
from conftest import FIXTURE_COURSE_TITLE, fake_response, text_block, tool_use_block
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

def test_direct_answer_returns_text_and_offers_tools(generator, search_tool_defs, make_text_response):
    generator.client.messages.create.return_value = make_text_response("Paris.")
    out = generator.generate_response("Capital of France?", tools=search_tool_defs, tool_manager=MagicMock())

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
    first = make_tool_use_response(tool_input=tool_input, block_id="toolu_abc", preamble="Let me search.")
    generator.client.messages.create.side_effect = [first, make_text_response("MCP is a protocol.")]
    manager = MagicMock()
    manager.execute_tool.return_value = "[MCP - Lesson 1]\nMCP connects apps to context."

    out = generator.generate_response("What is MCP?", tools=search_tool_defs, tool_manager=manager)

    assert out == "MCP is a protocol."
    manager.execute_tool.assert_called_once_with("search_course_content", **tool_input)

    first_call, second_call = calls(generator)
    msgs = second_call["messages"]
    assert msgs[0] == {"role": "user", "content": "What is MCP?"}
    assert msgs[1] == {"role": "assistant", "content": first.content}
    assert msgs[2] == {
        "role": "user",
        "content": [{
            "type": "tool_result",
            "tool_use_id": "toolu_abc",
            "content": "[MCP - Lesson 1]\nMCP connects apps to context.",
        }],
    }
    assert second_call["system"] == first_call["system"]
    # The first call's messages list must not be mutated by the follow-up
    assert len(first_call["messages"]) == 1


def test_tool_use_without_tool_manager_does_not_execute(generator, make_tool_use_response):
    generator.client.messages.create.return_value = make_tool_use_response(preamble="Searching")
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
        make_tool_use_response(tool_input={"query": "cosine similarity", "course_name": "Fixture"}),
        make_text_response("Cosine similarity compares embeddings."),
    ]
    out = generator.generate_response(
        "What is cosine similarity?", tools=manager.get_tool_definitions(), tool_manager=manager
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
        fake_response([tool_use_block("search_course_content", {"query": "x"}, "toolu_2"),
                       text_block("Final answer.")], "end_turn"),
    ]
    manager = MagicMock()
    manager.execute_tool.return_value = "r"
    assert generator.generate_response("q", tools=[{"name": "x"}], tool_manager=manager) == "Final answer."


def test_tool_exception_is_reported_to_claude_not_raised(generator, make_tool_use_response, make_text_response):
    generator.client.messages.create.side_effect = [
        make_tool_use_response(),
        make_text_response("Sorry, search failed."),
    ]
    manager = MagicMock()
    manager.execute_tool.side_effect = RuntimeError("chroma is down")

    out = generator.generate_response("q", tools=[{"name": "x"}], tool_manager=manager)

    assert out == "Sorry, search failed."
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
        make_tool_use_response(tool_input={"query": "embeddings", "course_title": "Fixture"}),
        make_text_response("answer"),
    ]
    out = generator.generate_response("q", tools=manager.get_tool_definitions(), tool_manager=manager)
    assert out == "answer"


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
