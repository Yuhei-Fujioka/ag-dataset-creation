---
name: blind-sql-pipeline
description: >-
  Use this skill when implementing or modifying DuckDB/SQL data pipelines in
  `workspace/pipelines/` under blind-data constraints after Design Gate approval.
---

# Blind SQL Pipeline Implementation Skill

## Core Rules

1. **Stage Decomposition**: Structure `run_pipeline(input_dir: Path, output_dir: Path) -> dict` into named temporary tables/CTEs (e.g., `_dedup` -> `_quarantine` -> `_enriched` -> `_islands` -> `_cohort` -> `_person_period`) rather than one monolithic query.
2. **Return Checkpoint Counts**: Return a concise dict of stage row counts (e.g., `input_rows`, `quarantined_rows`, `output_rows`) so WAP audit logs expose fan-out or drop-off immediately.
3. **SQL 3-Valued Logic Hygiene**:
   - Never write `action_type_code != 'M'` alone (it drops `NULL` base awards!). Always write `COALESCE(action_type_code, '') != 'M'`.
   - Guard denominators against zero or negative values (`CASE WHEN denom > 0 THEN num / denom ELSE NULL END`).
4. **Prevent Fan-Out**:
   - Pre-aggregate 1:N tables (`subawards`) to the parent key before joining.
   - Deduplicate SCD Type 2 joins (`entity_xwalk`, `code_master_scd`) with deterministic `ROW_NUMBER()` tie-breakers.
5. **Gaps & Islands Correctness**:
   - Always compute `running_max_end = MAX(span_end) OVER (PARTITION BY ... ORDER BY span_start, span_end ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)` to handle nested intervals properly. Never use `LAG(span_end)` alone.
6. **Point-in-Time Discipline**:
   - Filter every baseline covariate strictly on `action_date <= time_zero` and every person-period covariate strictly on `action_date <= period_start`.
7. **Deterministic Ordering**: Every `ROW_NUMBER()`, `FIRST()`, `LAST()`, and final `COPY ... TO` must have a complete deterministic tie-breaker chain.
8. **Verify via WAP**: Run `uv run harness test-track-b --task <TASK>` first, then `uv run harness run-blind --task <TASK> --check-idempotency`.
