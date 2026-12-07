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
