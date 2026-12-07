"""Tests for how RAGSystem (and the /api/query endpoint) handles content questions."""

import dataclasses
import importlib
import sys
from unittest.mock import MagicMock

import pytest

from config import config
from conftest import BACKEND_DIR, FIXTURE_COURSE_TITLE, FIXTURE_LESSON_LINKS
from rag_system import RAGSystem


def build_rag(store, tmp_dir, client=None) -> RAGSystem:
    """A RAGSystem wired to `store`, with a scripted Anthropic client."""
    cfg = dataclasses.replace(
        config, CHROMA_PATH=str(tmp_dir), ANTHROPIC_API_KEY="test-key"
    )
    rag = RAGSystem(cfg)
    rag.vector_store = store
    rag.search_tool.store = store
    rag.outline_tool.store = store
    rag.ai_generator.client = client or MagicMock()
    return rag


@pytest.fixture
def rag(temp_store, tmp_path):
    return build_rag(temp_store, tmp_path / "unused_chroma")


def script(rag, *responses):
    rag.ai_generator.client.messages.create.side_effect = list(responses)


def api_calls(rag):
    return [c.kwargs for c in rag.ai_generator.client.messages.create.call_args_list]


# ---------------------------------------------------------------------------
# Content questions through RAGSystem.query
# ---------------------------------------------------------------------------


def test_content_query_returns_answer_and_sources(
    rag, make_tool_use_response, make_text_response
):
    script(
        rag,
        make_tool_use_response(
            tool_input={
                "query": "metadata filtering",
                "course_name": "Fixture",
                "lesson_number": 2,
            }
        ),
        make_text_response("Filters restrict a search by metadata."),
    )
    session = rag.session_manager.create_session()

    answer, sources = rag.query(
        "How does metadata filtering work in lesson 2?", session
    )

    assert answer == "Filters restrict a search by metadata."
    assert sources, "content query produced no sources"
    for s in sources:
        assert set(s) == {"text", "url", "course_title", "lesson_number"}
        assert s["course_title"] == FIXTURE_COURSE_TITLE
        assert s["lesson_number"] == 2
        assert s["url"] == FIXTURE_LESSON_LINKS[2]
        assert s["text"] == f"{FIXTURE_COURSE_TITLE} - Lesson 2"


def test_query_sends_question_and_tools_to_claude(rag, make_text_response):
    script(rag, make_text_response("ok"))
    rag.query("What is an embedding?")
    first = api_calls(rag)[0]
    assert "What is an embedding?" in first["messages"][0]["content"]
    assert {t["name"] for t in first["tools"]} == {
        "search_course_content",
        "get_course_outline",
    }


def test_sources_are_reset_after_each_query(
    rag, make_tool_use_response, make_text_response
):
    script(
        rag,
        make_tool_use_response(tool_input={"query": "embeddings"}),
        make_text_response("first"),
        make_text_response("general answer"),
    )
    _, first_sources = rag.query("content question")
    _, second_sources = rag.query("general question")
    assert first_sources
    assert second_sources == []
    assert rag.search_tool.last_sources == []


def test_session_history_records_exchange_and_is_sent_next_time(
    rag, make_text_response
):
    script(rag, make_text_response("answer one"), make_text_response("answer two"))
    session = rag.session_manager.create_session()
    rag.query("question one", session)
    rag.query("question two", session)

    history = rag.session_manager.get_conversation_history(session)
    assert "User: question one" in history and "Assistant: answer one" in history
    assert "User: question one" in api_calls(rag)[1]["system"]


def test_general_question_has_no_sources(rag, make_text_response):
    script(rag, make_text_response("2 + 2 = 4"))
    answer, sources = rag.query("What is 2 + 2?")
    assert answer == "2 + 2 = 4"
    assert sources == []


def test_content_query_with_unknown_course_still_answers(
    rag, make_tool_use_response, make_text_response
):
    script(
        rag,
        make_tool_use_response(
            tool_input={"query": "x", "course_name": "Totally Different Thing"}
        ),
        make_text_response("No content found."),
    )
    # Nearest-match resolution means even an unrelated name resolves to the fixture course
    answer, _ = rag.query("question")
    assert answer == "No content found."


# ---------------------------------------------------------------------------
# /api/query endpoint: any exception in RAGSystem.query is the UI's "Query failed"
# ---------------------------------------------------------------------------


@pytest.fixture
def app_module(monkeypatch, tmp_path_factory):
    """Import backend/app.py without touching the real chroma_db."""
    from fastapi.testclient import (
        TestClient,
    )  # noqa: F401  (fail early if httpx is missing)

    monkeypatch.chdir(BACKEND_DIR)  # app.py mounts ../frontend relative to cwd
    if "app" not in sys.modules:
        monkeypatch.setattr(
            config, "CHROMA_PATH", str(tmp_path_factory.mktemp("app_chroma"))
        )
    return importlib.import_module("app")


def test_endpoint_returns_answer_and_sources(
    app_module, rag, monkeypatch, make_tool_use_response, make_text_response
):
    from fastapi.testclient import TestClient

    script(
        rag,
        make_tool_use_response(tool_input={"query": "embeddings"}),
        make_text_response("An embedding is..."),
    )
    monkeypatch.setattr(app_module, "rag_system", rag)

    resp = TestClient(app_module.app).post(
        "/api/query", json={"query": "What is an embedding?"}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["answer"] == "An embedding is..."
    assert body["session_id"]
    assert body["sources"] and body["sources"][0]["url"].startswith(
        "https://example.com/"
    )


def test_endpoint_turns_query_exception_into_500(app_module, rag, monkeypatch):
    from fastapi.testclient import TestClient

    rag.ai_generator.client.messages.create.side_effect = RuntimeError("boom")
    monkeypatch.setattr(app_module, "rag_system", rag)

    resp = TestClient(app_module.app).post("/api/query", json={"query": "anything"})

    # The frontend throws Error('Query failed') for any non-2xx response
    assert resp.status_code == 500
    assert resp.json()["detail"] == "boom"


# ---------------------------------------------------------------------------
# Live end to end: production config + production data + real Anthropic API
# ---------------------------------------------------------------------------


@pytest.mark.live
@pytest.mark.parametrize(
    "question",
    [
        "What is covered in lesson 1 of the MCP course?",
        "How does query expansion work in the Advanced Retrieval course?",
    ],
)
def test_live_content_query_end_to_end(real_store_copy, tmp_path, question):
    cfg = dataclasses.replace(config, CHROMA_PATH=str(tmp_path / "unused"))
    rag = RAGSystem(cfg)
    rag.vector_store = real_store_copy
    rag.search_tool.store = real_store_copy
    rag.outline_tool.store = real_store_copy

    answer, sources = rag.query(question, rag.session_manager.create_session())

    print(f"\nQ: {question}\nA: {answer}\nSources: {[s['text'] for s in sources]}")
    assert answer.strip()
    assert sources
