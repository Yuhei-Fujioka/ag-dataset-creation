# Agent Operating Guide (`AGENTS.md`)

This repository develops complex TTE/CCW data-processing pipelines in DuckDB/SQL under **blind-data constraints** (specifications and aggregate statistics only; raw rows live in an isolated Vault enforced by Hooks).

## Workflow (Design Gate + Autonomous Loop)

1. **Read inputs**: `specs/schema.md`, `specs/task_<LX>_spec.md`, `specs/contracts/*.yaml`, and `specs/profile_dev.json` (`uv run harness profile`).
2. **Design Gate (single human review)**: Write `workspace/designs/design_<lx>.md` using the `spec-to-design` skill. Cross-check spec assumptions against `specs/profile_dev.json` and list any contradictions or edge-case questions. Wait for human approval (`workspace/designs/design_<lx>.approved`).
3. **Autonomous Build & Verify** (after approval, one feature/stage at a time):
   - Track stage status in `workspace/features.json` and session notes in `workspace/progress.md`.
   - Implement staged DuckDB SQL in `workspace/pipelines/<lx>/run.py` exposing `run_pipeline(input_dir: Path, output_dir: Path) -> dict`.
   - Build Track B tests in `workspace/tests/` (7-category micro-fixtures, Hypothesis property tests, metamorphic PIT-leak & shuffle tests).
   - Run verification until green:
     ```bash
     ./scripts/check.sh <L1|L2|L3|L4>
     ```

## Core Commands

- `uv run harness profile [--table NAME]` — inspect pre-computed Dev statistics (zero raw rows).
- `uv run harness stats --spec <query.json>` — run k-anonymity (`n >= 10`) masked aggregate query.
- `uv run harness test-track-b [--task L1]` — run Track B unit, property, and metamorphic tests.
- `uv run harness run-blind --task L1 --check-idempotency` — run Write-Audit-Publish (WAP) blind execution on Dev data; full JSON logs are offloaded to `workspace/.harness_logs/`.
- `uv run harness audit-summary` — inspect structured JSONL execution metrics via DuckDB.

## Modular Skills (`.agents/skills/`)

Activate skills on demand rather than keeping long procedures in context:
- `spec-to-design` — Design Gate document creation & spec-vs-profile contradiction check.
- `blind-sql-pipeline` — Staged DuckDB/SQL implementation with deterministic tie-breakers & 3-valued logic safety.
- `synthetic-edge-testing` — 7-category micro-fixture matrix, Hypothesis property tests, and metamorphic PIT-leak tests.
- `stat-driven-debug` — Blind diagnosis from WAP failure summaries, offloaded logs, and `harness stats`.

## Pipeline Design Baseline

- Prefer set-based DuckDB SQL over row-by-row Python loops or loading full tables into Pandas.
- Use explicit deterministic `ORDER BY` tie-breakers in every window function (`ROW_NUMBER`, `FIRST`, `LAST`).
- Separate builder and adversarial testing: when writing Track B tests, derive edge cases strictly from the spec and approved design, not from the implementation code.
