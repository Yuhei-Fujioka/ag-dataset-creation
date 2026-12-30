---
name: stat-driven-debug
description: >-
  Use this skill when `harness run-blind` or Track B tests fail under blind-data
  constraints to diagnose root causes using offloaded logs, stage checkpoints, and
  k-anonymity safe statistics without inspecting raw data rows.
---

# Stat-Driven Blind Debugging Skill

## Procedure

1. **Read the concise stdout summary first**, then inspect only the relevant section of the offloaded JSON log (`workspace/.harness_logs/<file>.json`) when more detail is needed.
2. **Classify the failure mode**:
   - **Contract violation (NULL / type / PK duplicate / unseen label)**: Compare stage checkpoint counts to find which join caused fan-out or NULL propagation.
   - **Cross-table parity failure** (`Table1 <-> Table2` or `Attrition <-> Cohort`): Check boundary rounding in `CEIL(followup_days / 30.0)` and `followup_days = 0` handling.
   - **Face Validity failure**:
     - `clone_baseline_smd_zero` > 0: clone pair asymmetry or post-clone filtering bug.
     - `ccw_no_immortal_time_pinning`: pre-grace outcomes were dropped or assigned only to one arm.
     - `positive_control_cost_plus_overrun` <= 1.0: check `pricing_group` mapping or cumulative obligation sum.
3. **Form a hypothesis and verify safely**: Write a small JSON query spec and run `uv run harness stats --spec <query.json>` to confirm null rates, group frequencies (`k >= 10`), or quantiles.
4. **Add a minimal synthetic regression test** in `workspace/tests/` reproducing the bug BEFORE patching the SQL pipeline.
5. **Re-verify**: Run `./scripts/check.sh <TASK>`. Stop and escalate to the human if the same error fails 3 consecutive times or reveals a genuine spec contradiction.
