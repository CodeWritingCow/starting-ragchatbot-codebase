"""Shared fixtures for the backend test suite.

Run from the repo root with `uv run pytest` (pyproject puts backend/ on sys.path).
Live tests that call the real Anthropic API are skipped unless RUN_LIVE_TESTS=1.
"""

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from config import config
from document_processor import DocumentProcessor
from vector_store import VectorStore

BACKEND_DIR = Path(__file__).resolve().parent.parent
REAL_CHROMA_DIR = BACKEND_DIR / "chroma_db"

FIXTURE_COURSE_TITLE = "Fixture Course on Vector Databases"
FIXTURE_COURSE_LINK = "https://example.com/fixture-course"
FIXTURE_LESSON_LINKS = {
    0: "https://example.com/fixture-course/lesson-0",
    1: "https://example.com/fixture-course/lesson-1",
    2: "https://example.com/fixture-course/lesson-2",
}

FIXTURE_COURSE_TEXT = f"""Course Title: {FIXTURE_COURSE_TITLE}
Course Link: {FIXTURE_COURSE_LINK}
Course Instructor: Test Instructor

Lesson 0: Introduction
Lesson Link: {FIXTURE_LESSON_LINKS[0]}
Welcome to the fixture course. In this course you will learn how vector databases store embeddings. We will keep the material short so the tests run quickly.

Lesson 1: Embeddings and Similarity
Lesson Link: {FIXTURE_LESSON_LINKS[1]}
An embedding is a list of numbers that captures the meaning of a piece of text. Cosine similarity compares two embeddings by the angle between them. The zebrafish example shows that similar sentences land close together in embedding space.

Lesson 2: Metadata Filtering
Lesson Link: {FIXTURE_LESSON_LINKS[2]}
Metadata filters restrict a vector search to documents whose metadata matches a condition. The where clause in Chroma lets you filter by course title or lesson number. Filtering by lesson keeps answers focused on the lesson the student asked about.
"""


# ---------------------------------------------------------------------------
# Live-test gating
# ---------------------------------------------------------------------------


def pytest_runtest_setup(item):
    if "live" in item.keywords:
        if os.getenv("RUN_LIVE_TESTS") != "1":
            pytest.skip("live API test: set RUN_LIVE_TESTS=1 to run")
        if not config.ANTHROPIC_API_KEY:
            pytest.skip("live API test: ANTHROPIC_API_KEY is not set")


# ---------------------------------------------------------------------------
# Vector store fixtures (session scoped: loading the embedding model is slow)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def fixture_course_file(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("docs") / "fixture_course.txt"
    path.write_text(FIXTURE_COURSE_TEXT, encoding="utf-8")
    return path


@pytest.fixture(scope="session")
def temp_store(tmp_path_factory, fixture_course_file) -> VectorStore:
    """A real VectorStore on a temp dir, seeded with the fixture course."""
    chroma_dir = tmp_path_factory.mktemp("chroma")
    store = VectorStore(str(chroma_dir), config.EMBEDDING_MODEL, config.MAX_RESULTS)
    processor = DocumentProcessor(config.CHUNK_SIZE, config.CHUNK_OVERLAP)
    course, chunks = processor.process_course_document(str(fixture_course_file))
    store.add_course_metadata(course)
    store.add_course_content(chunks)
    return store


@pytest.fixture(scope="session")
def real_store_copy(tmp_path_factory) -> VectorStore:
    """A copy of the production backend/chroma_db, opened with production config."""
    if not (REAL_CHROMA_DIR / "chroma.sqlite3").exists():
        pytest.skip("backend/chroma_db has not been built yet")
    dest = tmp_path_factory.mktemp("real_chroma") / "chroma_db"
    shutil.copytree(REAL_CHROMA_DIR, dest)
    return VectorStore(str(dest), config.EMBEDDING_MODEL, config.MAX_RESULTS)


# ---------------------------------------------------------------------------
# Fake Anthropic responses
# ---------------------------------------------------------------------------


def text_block(text: str):
    return SimpleNamespace(type="text", text=text)


def tool_use_block(name: str, tool_input: dict, block_id: str = "toolu_test_1"):
    return SimpleNamespace(type="tool_use", id=block_id, name=name, input=tool_input)


def fake_response(content, stop_reason: str = "end_turn"):
    return SimpleNamespace(content=list(content), stop_reason=stop_reason)


@pytest.fixture
def make_text_response():
    return lambda text: fake_response([text_block(text)], "end_turn")


@pytest.fixture
def make_tool_use_response():
    def _make(
        name="search_course_content",
        tool_input=None,
        block_id="toolu_test_1",
        preamble=None,
    ):
        blocks = [text_block(preamble)] if preamble else []
        blocks.append(
            tool_use_block(name, tool_input or {"query": "embeddings"}, block_id)
        )
        return fake_response(blocks, "tool_use")

    return _make


# ---------------------------------------------------------------------------
# API test app
#
# backend/app.py builds a real RAGSystem at import time and mounts ../frontend,
# which depends on the working directory. Tests instead use this app, which
# mirrors the API routes of app.py, takes the RAG system as an argument, and
# serves a throwaway frontend directory. Keep the routes in step with app.py.
# ---------------------------------------------------------------------------

TEST_SESSION_ID = "session_test_1"
TEST_INDEX_HTML = (
    "<!DOCTYPE html><html><body><h1>Course Materials Assistant</h1></body></html>"
)


def create_test_app(rag_system, frontend_dir: Path):
    from typing import List, Optional

    from fastapi import FastAPI, HTTPException
    from fastapi.staticfiles import StaticFiles
    from pydantic import BaseModel

    class QueryRequest(BaseModel):
        query: str
        session_id: Optional[str] = None

    class Source(BaseModel):
        text: str
        url: Optional[str] = None
        course_title: Optional[str] = None
        lesson_number: Optional[int] = None

    class QueryResponse(BaseModel):
        answer: str
        sources: List[Source]
        session_id: str

    class CourseStats(BaseModel):
        total_courses: int
        course_titles: List[str]

    app = FastAPI(title="Course Materials RAG System (test)")

    @app.post("/api/query", response_model=QueryResponse)
    async def query_documents(request: QueryRequest):
        try:
            session_id = request.session_id
            if not session_id:
                session_id = rag_system.session_manager.create_session()
            answer, sources = rag_system.query(request.query, session_id)
            return QueryResponse(answer=answer, sources=sources, session_id=session_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/courses", response_model=CourseStats)
    async def get_course_stats():
        try:
            analytics = rag_system.get_course_analytics()
            return CourseStats(
                total_courses=analytics["total_courses"],
                course_titles=analytics["course_titles"],
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @app.delete("/api/session/{session_id}")
    async def delete_session(session_id: str):
        rag_system.session_manager.delete_session(session_id)
        return {"status": "ok"}

    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="static")
    return app


@pytest.fixture
def mock_rag_system():
    """A stand-in RAGSystem with canned answers; tests override return values as needed."""
    from unittest.mock import MagicMock

    rag = MagicMock()
    rag.session_manager.create_session.return_value = TEST_SESSION_ID
    rag.query.return_value = (
        "An embedding is a list of numbers that captures meaning.",
        [
            {
                "text": f"{FIXTURE_COURSE_TITLE} - Lesson 1",
                "url": FIXTURE_LESSON_LINKS[1],
                "course_title": FIXTURE_COURSE_TITLE,
                "lesson_number": 1,
            }
        ],
    )
    rag.get_course_analytics.return_value = {
        "total_courses": 1,
        "course_titles": [FIXTURE_COURSE_TITLE],
    }
    return rag


@pytest.fixture
def test_frontend_dir(tmp_path) -> Path:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text(TEST_INDEX_HTML, encoding="utf-8")
    (frontend / "script.js").write_text("console.log('test');", encoding="utf-8")
    return frontend


@pytest.fixture
def client(mock_rag_system, test_frontend_dir):
    from fastapi.testclient import TestClient

    with TestClient(create_test_app(mock_rag_system, test_frontend_dir)) as c:
        yield c
