# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A RAG chatbot that answers questions about course transcripts in `docs/`. FastAPI backend (`backend/`), vanilla HTML/JS frontend (`frontend/`, served by FastAPI as static files), ChromaDB for vectors, `sentence-transformers` (`all-MiniLM-L6-v2`) for embeddings, and Anthropic's Claude for answers via tool calling.

## Commands

Python 3.13, dependencies managed with `uv`. Always use `uv` to run the server and any Python command (`uv run ...`), and manage every dependency through uv (`uv add <pkg>`, `uv remove <pkg>`, `uv sync`) so `pyproject.toml` and `uv.lock` stay the single source of truth. Never call `pip` directly or edit `uv.lock` by hand. Requires `ANTHROPIC_API_KEY` in a root `.env` (copy `.env.example`).

```bash
uv sync                                          # install dependencies from uv.lock
uv add <package>                                 # add a dependency (updates pyproject.toml + uv.lock)
uv run python <file>.py                          # run any Python file (never plain `python`)
cd backend && uv run uvicorn app:app --reload --port 8000   # run (or ./run.sh in Git Bash)
```

- UI at http://localhost:8000, Swagger at http://localhost:8000/docs.
- The server **must be started from `backend/`**: `app.py` uses `../docs`, `../frontend`, and `config.py` uses `./chroma_db`, all relative to the working directory.
- Tests live in `backend/tests/` (pytest, configured in `pyproject.toml`): run `uv run pytest` from the repo root. Tests marked `live` call the real Anthropic API and are skipped unless `RUN_LIVE_TESTS=1` (e.g. `RUN_LIVE_TESTS=1 uv run pytest -m live -s`). Python code is formatted with `black` (dev dependency, config under `[tool.black]` in `pyproject.toml`): run `./scripts/format.sh` (or `uv run black .`) to format, and `./scripts/quality.sh` to run `black --check` plus pytest without changing files. No linter is configured. `main.py` at the root is an unused placeholder.

## Architecture

`RAGSystem` (`backend/rag_system.py`) is the orchestrator; `app.py` creates one instance at import time and every request shares it. All tunables (model, chunk size/overlap, result count, history length, Chroma path) live in `backend/config.py`.

**Ingestion** runs on FastAPI startup (`add_course_folder("../docs")`):
- `DocumentProcessor` expects a fixed file format: lines 1–3 are `Course Title:`, `Course Link:`, `Course Instructor:`; then `Lesson N: <title>` markers, each optionally followed by a `Lesson Link:` line. Text is split into sentence-based chunks (800 chars, 100 overlap).
- `VectorStore` writes two Chroma collections: `course_catalog` (one doc per course, ID = course title, lessons stored as a JSON string in metadata) and `course_content` (chunks, metadata `course_title`/`lesson_number`/`chunk_index`).
- Courses whose title already exists in the catalog are skipped. Chroma persists to `backend/chroma_db/`, so changes to `docs/` files or chunking settings only take effect after deleting that folder (or calling `add_course_folder(..., clear_existing=True)`).

**Query path** (`POST /api/query` → `RAGSystem.query`):
1. History from `SessionManager` (in-memory, last `MAX_HISTORY` exchanges) is appended to the **system prompt** as text, not sent as message turns.
2. `AIGenerator.generate_response` calls Claude with the tool definitions from `ToolManager`. If `stop_reason == "tool_use"`, `_handle_tool_execution` runs the tools and makes a **second** Claude call with no tools, so at most one round of tool use per query.
3. The only tool, `CourseSearchTool` (`search_course_content`), calls `VectorStore.search`: an optional `course_name` is first resolved to a full title by vector search over `course_catalog` (nearest match, no threshold), then `course_content` is queried with a `where` filter on title/lesson.
4. Sources shown in the UI are not returned by Claude: the tool stores them in `last_sources` during formatting, and `RAGSystem` reads them via `ToolManager.get_last_sources()` then calls `reset_sources()`.

To add a tool: subclass `Tool` in `search_tools.py` (implement `get_tool_definition` returning an Anthropic tool schema, and `execute`), then `register_tool` it in `RAGSystem.__init__`. Expose a `last_sources` attribute if it should contribute UI sources.

**Frontend** (`frontend/script.js`) keeps `session_id` from the first response and sends it on later queries; answers are rendered with `marked`. `GET /api/courses` feeds the sidebar stats. `app.py` serves the frontend with plain `StaticFiles`; the no-cache `DevStaticFiles` class there is defined but unused.
