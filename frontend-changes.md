# Frontend Changes: Dark/Light Theme Toggle

Users can now switch between dark and light themes with an icon button fixed in the top-right corner. Dark is still the default look.

## Files changed

### `frontend/index.html`
- `<html>` now has a `data-theme` attribute (`"dark"` or `"light"`). All theme switching hangs off this attribute.
- A small inline script in `<head>` runs before first paint. It applies the saved theme from `localStorage`, or the OS preference (`prefers-color-scheme`) if nothing is saved, so the page never flashes the wrong theme.
- New `<button id="themeToggle" class="theme-toggle">` at the top of `<body>`. It holds a sun and a moon SVG icon, both `aria-hidden`. Its `aria-label`/`title` says what clicking will do ("Switch to light theme" / "Switch to dark theme").
- Cache-busting query strings bumped from `v=11` to `v=12` for `style.css` and `script.js`.

### `frontend/style.css`
- **Theme variables:** the existing dark palette now applies to `:root` and `:root[data-theme="dark"]`. A new `:root[data-theme="light"]` block overrides every variable with light colors:
  - Backgrounds `#f8fafc` / surfaces `#ffffff` / hover `#f1f5f9`
  - Text `#0f172a` (primary) and `#475569` (secondary). Both pass WCAG AA contrast on the light backgrounds.
  - Primary blue `#2563eb` (hover `#1d4ed8`), which passes AA as text on white
  - Borders `#e2e8f0`, softer shadows, and a light gray assistant bubble (`#eef2f7`) so messages stand out from the page
  - `color-scheme` is set for each theme, so native scrollbars and form controls match.
- **Hard-coded colors moved into variables** so both themes cover every element: source chips (bg, border, text, hover, focus), inline code/pre background, welcome-message shadow, send-button hover shadow, error and success message text, and the assistant bubble (`--assistant-bubble`).
- **Smooth switching:** the `html.theme-transition` class crossfades background, text, border, shadow and fill colors over 0.3s. JS adds it only while switching, so the existing hover and focus transitions keep their own timing.
- **Toggle button (`.theme-toggle`):** a 42px round button fixed top-right that uses the surface, border and shadow variables to match the sidebar styling. On hover it turns the primary color and lifts slightly, the same as the send button. It shows a `:focus-visible` focus ring using `--focus-ring`. The sun and moon icons swap with a rotate, scale and fade animation (sun in dark mode, moon in light mode).
- `prefers-reduced-motion: reduce` turns off the toggle and theme-crossfade animations.
- Mobile (≤768px): the toggle sits a bit closer to the corner, and `.chat-messages` gets extra top padding so the first message isn't hidden under the button.
- Small fix: the markdown blockquote border used an undefined `var(--primary)`. It now uses `var(--primary-color)`.

### `frontend/script.js`
- New `setupThemeToggle()`, called on `DOMContentLoaded`. Clicking the button switches `data-theme` between `dark` and `light`, saves the choice to `localStorage` (`theme` key, wrapped in try/catch for when storage isn't available) and updates the button's `aria-label`/`title`.
- `applyTheme(theme, animate)` adds `theme-transition` to `<html>` for about 350ms during the switch so the color change animates smoothly.
- Keyboard use comes from the native `<button>`: Tab focuses it, and Enter or Space toggles it.

---

# Code quality tooling changes

## Summary

Added `black` as the project's automatic code formatter, applied it across the codebase, and added development scripts for formatting and running quality checks.

## Frontend impact

**No frontend files were changed.** `black` formats Python only, so `frontend/index.html`, `frontend/script.js` and `frontend/style.css` are untouched and the UI behaves exactly as before.

## Changes

### Tooling
- `pyproject.toml`
  - Added `black` to the `dev` dependency group (via `uv add --dev black`; `uv.lock` updated).
  - Added a `[tool.black]` section: line length 88, target `py313`, excluding `backend/chroma_db` and `docs`.

### Development scripts (new `scripts/` folder, Git Bash)
- `scripts/format.sh`: formats all Python code in place (`uv run black .`).
- `scripts/quality.sh`: runs every check without changing files and exits non-zero on failure:
  1. `uv run black --check --diff .`
  2. `uv run pytest`

### Formatting pass
- Ran `black` over the codebase. 13 Python files were reformatted (every file in `backend/` and `backend/tests/`; `main.py` already conformed). These are whitespace, quote and line-wrapping changes only; behavior is unchanged.

### Docs
- `CLAUDE.md`: replaced "No linter or formatter is configured" with how to use the new formatter and scripts.

## Verification
- `./scripts/quality.sh` passes: black reports no changes needed; pytest shows 44 passed, 7 skipped (the `live` tests).

## Usage
```bash
./scripts/format.sh    # auto-format
./scripts/quality.sh   # check formatting + run tests (CI-friendly)
```

---

# Frontend changes

**None.** This feature adds API testing infrastructure on the backend. No file in `frontend/` changed.
The new tests do check that the frontend gets served at `/`, using a temp stand-in `index.html`.

## What changed

### `pyproject.toml` (`[tool.pytest.ini_options]`)
- `addopts = ["-ra", "--strict-markers", "--tb=short"]`: prints a summary of skips and failures, rejects unknown markers, and keeps tracebacks short.
- `python_files = ["test_*.py"]`.
- New `api` marker. Run only the endpoint tests with `uv run pytest -m api`.
- `filterwarnings` hides the `resource_tracker` warning that `app.py` also hides.

### `backend/tests/conftest.py` (added to the existing file)
- `create_test_app(rag_system, frontend_dir)` builds a FastAPI app with the same routes as `backend/app.py`:
  `POST /api/query`, `GET /api/courses`, `DELETE /api/session/{id}`, and a `StaticFiles` mount at `/`.
  It takes the RAG system as an argument and serves a temp directory, so it never imports `app.py`.
  Importing `app.py` would build a real `RAGSystem` and mount `../frontend` relative to the working directory.
  **When routes in `app.py` change, update this copy too.**
- Fixtures:
  - `mock_rag_system`: a `MagicMock` with canned session ID, answer, sources and course stats.
  - `test_frontend_dir`: a temp `index.html` and `script.js`.
  - `client`: a `TestClient` for the test app.

### `backend/tests/test_api.py` (new, 20 tests)
- `/api/query`:
  - Returns the answer and sources, and creates a session when none is given.
  - Reuses a session ID that is passed in.
  - Handles an empty source list.
  - Fills missing optional source fields with null.
  - Returns 422 for invalid bodies or non-JSON input.
  - Turns an exception into a 500 with `detail`, and returns 500 for a malformed source.
  - A `GET` returns 404, not 405, because the request falls through to the static mount.
- `/api/courses`:
  - Returns the stats, including for an empty catalog.
  - Returns 500 on an exception or when a key is missing.
- `DELETE /api/session/{id}`: returns `{"status": "ok"}` and passes the ID on.
- `/`:
  - Serves `index.html` and other static files.
  - Returns 404 for unknown files.
  - `/api/*` routes still answer even though the catch-all mount exists.

## Result
`uv run pytest`: 65 passed, 7 skipped (4 live tests, plus 3 that need `backend/chroma_db`).
