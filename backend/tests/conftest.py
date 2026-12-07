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
