#!/bin/bash
# Auto-format all Python code with black.
set -e
cd "$(dirname "$0")/.."

echo "Formatting Python code with black..."
uv run black .
echo "Done."
