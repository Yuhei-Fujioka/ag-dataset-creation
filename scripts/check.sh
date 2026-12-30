#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"
TASK="${1:-}"

echo "=== [1/3] Ruff lint check on workspace/ ==="
uv run ruff check workspace/ harness/

echo "=== [2/3] Track B synthetic, property & metamorphic tests ==="
if [ -n "$TASK" ]; then
  uv run harness test-track-b --task "$TASK"
else
  uv run harness test-track-b
fi

if [ -n "$TASK" ]; then
  echo "=== [3/3] WAP Blind Run + Idempotency Replay ($TASK) ==="
  uv run harness run-blind --task "$TASK" --check-idempotency
else
  echo "=== [3/3] Skipping run-blind (pass L1|L2|L3|L4 as arg to run WAP) ==="
fi
