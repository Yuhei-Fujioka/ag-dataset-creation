#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

uv sync
uv run harness --help >/dev/null
echo "[init] Environment ready: $(uv run python --version), duckdb $(uv run python -c 'import duckdb; print(duckdb.__version__)')"
