#!/bin/bash
# Run all code quality checks without modifying files.
# Exits non-zero if any check fails (suitable for CI or pre-push).
set -e
cd "$(dirname "$0")/.."

echo "==> Checking formatting (black)..."
uv run black --check --diff .

echo "==> Running tests (pytest)..."
uv run pytest

echo "All quality checks passed."
