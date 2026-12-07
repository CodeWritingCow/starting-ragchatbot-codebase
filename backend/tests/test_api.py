"""Request/response tests for the FastAPI endpoints.

These run against `create_test_app` (see conftest.py), which mirrors the routes of
backend/app.py with a mocked RAGSystem and a temp frontend directory, so nothing
here loads the embedding model, touches chroma_db or calls Anthropic.
"""

import pytest

from conftest import (
    FIXTURE_COURSE_TITLE,
    FIXTURE_LESSON_LINKS,
    TEST_INDEX_HTML,
    TEST_SESSION_ID,
)

pytestmark = pytest.mark.api


# ---------------------------------------------------------------------------
# POST /api/query
# ---------------------------------------------------------------------------


def test_query_returns_answer_sources_and_new_session(client, mock_rag_system):
    resp = client.post("/api/query", json={"query": "What is an embedding?"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["answer"] == "An embedding is a list of numbers that captures meaning."
    assert body["session_id"] == TEST_SESSION_ID
    assert body["sources"] == [
        {
            "text": f"{FIXTURE_COURSE_TITLE} - Lesson 1",
            "url": FIXTURE_LESSON_LINKS[1],
            "course_title": FIXTURE_COURSE_TITLE,
            "lesson_number": 1,
        }
    ]
    mock_rag_system.session_manager.create_session.assert_called_once_with()
    mock_rag_system.query.assert_called_once_with(
        "What is an embedding?", TEST_SESSION_ID
    )


def test_query_reuses_given_session(client, mock_rag_system):
    resp = client.post(
        "/api/query", json={"query": "And lesson 2?", "session_id": "session_existing"}
    )

    assert resp.status_code == 200
    assert resp.json()["session_id"] == "session_existing"
    mock_rag_system.session_manager.create_session.assert_not_called()
    mock_rag_system.query.assert_called_once_with("And lesson 2?", "session_existing")


def test_query_with_no_sources(client, mock_rag_system):
    mock_rag_system.query.return_value = ("Hello! Ask me about a course.", [])

    resp = client.post("/api/query", json={"query": "hi"})

    assert resp.status_code == 200
    assert resp.json()["sources"] == []


def test_query_fills_optional_source_fields_with_null(client, mock_rag_system):
    mock_rag_system.query.return_value = ("Answer", [{"text": "Some Course"}])

    resp = client.post("/api/query", json={"query": "q"})

    assert resp.json()["sources"] == [
        {
            "text": "Some Course",
            "url": None,
            "course_title": None,
            "lesson_number": None,
        }
    ]


@pytest.mark.parametrize(
    "payload", [{}, {"session_id": "s"}, {"query": None}, {"query": 123}]
)
def test_query_rejects_invalid_body(client, mock_rag_system, payload):
    resp = client.post("/api/query", json=payload)

    assert resp.status_code == 422
    mock_rag_system.query.assert_not_called()


def test_query_rejects_non_json_body(client):
    resp = client.post(
        "/api/query", content="not json", headers={"Content-Type": "text/plain"}
    )

    assert resp.status_code == 422


def test_query_error_becomes_500_with_detail(client, mock_rag_system):
    mock_rag_system.query.side_effect = RuntimeError("Anthropic API unavailable")

    resp = client.post("/api/query", json={"query": "q"})

    assert resp.status_code == 500
    assert resp.json() == {"detail": "Anthropic API unavailable"}


def test_query_malformed_source_becomes_500(client, mock_rag_system):
    mock_rag_system.query.return_value = (
        "Answer",
        [{"url": "https://example.com"}],
    )  # no "text"

    resp = client.post("/api/query", json={"query": "q"})

    assert resp.status_code == 500


def test_get_on_query_falls_through_to_static_404(client, mock_rag_system):
    # Not 405: a non-matching method falls through to the catch-all "/" static mount,
    # which has no api/query file. Same behavior as backend/app.py.
    assert client.get("/api/query").status_code == 404
    mock_rag_system.query.assert_not_called()


# ---------------------------------------------------------------------------
# GET /api/courses
# ---------------------------------------------------------------------------


def test_courses_returns_stats(client, mock_rag_system):
    resp = client.get("/api/courses")

    assert resp.status_code == 200
    assert resp.json() == {"total_courses": 1, "course_titles": [FIXTURE_COURSE_TITLE]}
    mock_rag_system.get_course_analytics.assert_called_once_with()


def test_courses_when_catalog_is_empty(client, mock_rag_system):
    mock_rag_system.get_course_analytics.return_value = {
        "total_courses": 0,
        "course_titles": [],
    }

    resp = client.get("/api/courses")

    assert resp.status_code == 200
    assert resp.json() == {"total_courses": 0, "course_titles": []}


def test_courses_error_becomes_500(client, mock_rag_system):
    mock_rag_system.get_course_analytics.side_effect = RuntimeError("chroma is down")

    resp = client.get("/api/courses")

    assert resp.status_code == 500
    assert resp.json() == {"detail": "chroma is down"}


def test_courses_missing_key_becomes_500(client, mock_rag_system):
    mock_rag_system.get_course_analytics.return_value = {"total_courses": 3}

    assert client.get("/api/courses").status_code == 500


# ---------------------------------------------------------------------------
# DELETE /api/session/{session_id}
# ---------------------------------------------------------------------------


def test_delete_session(client, mock_rag_system):
    resp = client.delete("/api/session/session_abc")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    mock_rag_system.session_manager.delete_session.assert_called_once_with(
        "session_abc"
    )


# ---------------------------------------------------------------------------
# Static frontend at /
# ---------------------------------------------------------------------------


def test_root_serves_index_html(client):
    resp = client.get("/")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert resp.text == TEST_INDEX_HTML


def test_root_serves_frontend_assets(client):
    resp = client.get("/script.js")

    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]


def test_unknown_static_path_is_404(client):
    assert client.get("/does-not-exist.css").status_code == 404


def test_api_routes_take_precedence_over_static_mount(client):
    # The "/" mount is registered last, so /api/* must still reach the endpoints.
    assert client.get("/api/courses").headers["content-type"] == "application/json"
