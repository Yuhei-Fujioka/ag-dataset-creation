---
name: spec-to-design
description: >-
  Use this skill when starting a new data engineering task (L1-L4) to translate a task
  specification and Dev statistical profile into a reviewable Design Gate document
  (`workspace/designs/design_<task>.md`) before writing pipeline code.
---

# Spec-to-Design (Design Gate Skill)

## Procedure

1. Read `specs/schema.md`, `specs/task_<TASK>_spec.md`, the relevant `specs/contracts/*.yaml`, and `specs/profile_dev.json` (via `uv run harness profile --table <table>`).
2. Copy `workspace/designs/TEMPLATE.md` to `workspace/designs/design_<task>.md`.
3. Fill every section explicitly:
   - **Output Grain & Contracts**: Primary key, row meaning, strict column types.
   - **GSDM Semantic Mapping**: Confirm transaction-delta sums (`federal_action_obligation`), `NULL` vs `'M'` 3-valued logic, `current_end_date` vs `potential_end_date`, and 1:N pre-aggregation for `subawards`.
   - **Temporal & Boundary Table**: Explicitly state every inequality (`<` vs `<=`, `[start, end]` vs `[start, end)`), gap threshold, tie-break order, and Point-in-Time cutoff.
   - **Spec-vs-Profile Contradiction Audit**: Compare every assumption stated in the spec against `specs/profile_dev.json` (especially `null_rate`, `negative_rate`, `reversed_span_rate`, `extreme_end_date_rate`, `base_award_negative_rate`). List every discrepancy as a numbered question for the human reviewer.
   - **Track B Test Plan**: Map the 7 unit-test categories and metamorphic tests planned for this task.
4. Present `workspace/designs/design_<task>.md` and open questions to the human reviewer. Do not edit `workspace/pipelines/<task>/` until `workspace/designs/design_<task>.approved` exists.
