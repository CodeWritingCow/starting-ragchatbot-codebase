"""Tests for CourseSearchTool.execute: output text and the sources it records."""

from unittest.mock import MagicMock

import pytest

from conftest import FIXTURE_COURSE_LINK, FIXTURE_COURSE_TITLE, FIXTURE_LESSON_LINKS
from search_tools import CourseSearchTool
from vector_store import SearchResults

# ---------------------------------------------------------------------------
# Unit tests: mocked VectorStore
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_store():
    store = MagicMock()
    store.get_lesson_link.side_effect = lambda title, n: f"https://lesson/{title}/{n}"
    store.get_course_link.side_effect = lambda title: f"https://course/{title}"
    return store


def results(docs, metas):
    return SearchResults(documents=docs, metadata=metas, distances=[0.1] * len(docs))


def test_execute_passes_arguments_to_store(mock_store):
    mock_store.search.return_value = results([], [])
    CourseSearchTool(mock_store).execute(
        "what is MCP", course_name="MCP", lesson_number=2
    )
    mock_store.search.assert_called_once_with(
        query="what is MCP", course_name="MCP", lesson_number=2
    )


def test_execute_formats_results_with_headers(mock_store):
    mock_store.search.return_value = results(
        ["chunk about servers", "chunk with no lesson"],
        [
            {"course_title": "MCP", "lesson_number": 3},
            {"course_title": "MCP", "lesson_number": None},
        ],
    )
    out = CourseSearchTool(mock_store).execute("servers")
    assert out == "[MCP - Lesson 3]\nchunk about servers\n\n[MCP]\nchunk with no lesson"


def test_execute_records_sources_with_lesson_link_and_course_fallback(mock_store):
    mock_store.get_lesson_link.side_effect = lambda title, n: (
        None if n == 2 else f"https://lesson/{n}"
    )
    mock_store.search.return_value = results(
        ["a", "b", "c"],
        [
            {"course_title": "MCP", "lesson_number": 1},
            {
                "course_title": "MCP",
                "lesson_number": 2,
            },  # no lesson link -> course link
            {"course_title": "MCP", "lesson_number": None},  # course-level chunk
        ],
    )
    tool = CourseSearchTool(mock_store)
    tool.execute("q")
    assert tool.last_sources == [
        {
            "text": "MCP - Lesson 1",
            "url": "https://lesson/1",
            "course_title": "MCP",
            "lesson_number": 1,
        },
        {
            "text": "MCP - Lesson 2",
            "url": "https://course/MCP",
            "course_title": "MCP",
            "lesson_number": 2,
        },
        {
            "text": "MCP",
            "url": "https://course/MCP",
            "course_title": "MCP",
            "lesson_number": None,
        },
    ]


def test_execute_text_contains_no_urls(mock_store):
    mock_store.search.return_value = results(
        ["body"], [{"course_title": "MCP", "lesson_number": 1}]
    )
    assert "http" not in CourseSearchTool(mock_store).execute("q")


def test_link_lookup_is_cached_per_course_and_lesson(mock_store):
    mock_store.search.return_value = results(
        ["a", "b", "c"],
        [{"course_title": "MCP", "lesson_number": 1}] * 3,
    )
    CourseSearchTool(mock_store).execute("q")
    assert mock_store.get_lesson_link.call_count == 1


def test_execute_returns_store_error_verbatim(mock_store):
    mock_store.search.return_value = SearchResults.empty(
        "No course found matching 'Nope'"
    )
    tool = CourseSearchTool(mock_store)
    assert tool.execute("q", course_name="Nope") == "No course found matching 'Nope'"
    assert tool.last_sources == []


@pytest.mark.parametrize(
    "course_name, lesson_number, expected",
    [
        (None, None, "No relevant content found."),
        ("MCP", None, "No relevant content found in course 'MCP'."),
        (None, 3, "No relevant content found in lesson 3."),
        ("MCP", 3, "No relevant content found in course 'MCP' in lesson 3."),
        (
            None,
            0,
            "No relevant content found in lesson 0.",
        ),  # courses start at Lesson 0
    ],
)
def test_execute_empty_message_names_filters(
    mock_store, course_name, lesson_number, expected
):
    mock_store.search.return_value = results([], [])
    out = CourseSearchTool(mock_store).execute(
        "q", course_name=course_name, lesson_number=lesson_number
    )
    assert out == expected


# ---------------------------------------------------------------------------
# Integration: real VectorStore seeded with the fixture course
# ---------------------------------------------------------------------------


def test_real_store_returns_matching_lesson_text(temp_store):
    tool = CourseSearchTool(temp_store)
    out = tool.execute("What is cosine similarity between embeddings?")
    assert "Cosine similarity" in out
    assert f"[{FIXTURE_COURSE_TITLE} - Lesson 1]" in out
    assert tool.last_sources, "search found content but recorded no sources"


def test_real_store_resolves_partial_course_name(temp_store):
    tool = CourseSearchTool(temp_store)
    out = tool.execute("embeddings", course_name="Fixture")
    assert not out.startswith("No ")
    assert all(s["course_title"] == FIXTURE_COURSE_TITLE for s in tool.last_sources)


def test_real_store_lesson_filter_restricts_results(temp_store):
    tool = CourseSearchTool(temp_store)
    out = tool.execute("filtering", course_name="Fixture", lesson_number=2)
    assert "Metadata filters" in out
    assert {s["lesson_number"] for s in tool.last_sources} == {2}
    assert {s["url"] for s in tool.last_sources} == {FIXTURE_LESSON_LINKS[2]}


def test_real_store_course_level_link_is_available(temp_store):
    assert temp_store.get_course_link(FIXTURE_COURSE_TITLE) == FIXTURE_COURSE_LINK


# ---------------------------------------------------------------------------
# Integration: a copy of the production chroma_db with production config
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query, course_name, lesson_number",
    [
        ("What is the Model Context Protocol?", None, None),
        ("What is covered in this lesson?", "MCP", 1),
        ("How does query expansion improve retrieval?", "Advanced Retrieval", None),
    ],
)
def test_production_data_returns_content(
    real_store_copy, query, course_name, lesson_number
):
    tool = CourseSearchTool(real_store_copy)
    out = tool.execute(query, course_name=course_name, lesson_number=lesson_number)
    assert not out.startswith(("No ", "Search error")), out
    assert tool.last_sources
    assert all(
        s["url"] for s in tool.last_sources
    ), "every production source should have a link"


# ---------------------------------------------------------------------------
# ToolManager: sources across several tool calls in one query
# ---------------------------------------------------------------------------


def test_execute_clears_stale_sources_when_next_search_is_empty(mock_store):
    tool = CourseSearchTool(mock_store)
    tool.last_sources = [{"text": "stale"}]
    mock_store.search.return_value = results([], [])
    tool.execute("q")
    assert tool.last_sources == []


def test_manager_collects_sources_from_each_call_in_order(mock_store):
    from search_tools import CourseOutlineTool, ToolManager

    mock_store.get_course_outline.return_value = {
        "title": "Course A",
        "course_link": "https://a",
        "lessons": [],
    }
    mock_store.search.return_value = results(
        ["text"], [{"course_title": "Course B", "lesson_number": 3}]
    )
    manager = ToolManager()
    manager.register_tool(CourseSearchTool(mock_store))
    manager.register_tool(CourseOutlineTool(mock_store))

    manager.execute_tool("get_course_outline", course_title="A")
    manager.execute_tool("search_course_content", query="q")

    assert [s["text"] for s in manager.get_last_sources()] == [
        "Course A",
        "Course B - Lesson 3",
    ]

    manager.reset_sources()
    assert manager.get_last_sources() == []
    assert all(t.last_sources == [] for t in manager.tools.values())
