# Design Gate Document: Task <L1|L2|L3|L4>

> **Human Review Gate**: Pipeline implementation in `workspace/pipelines/<task>/` is blocked by Hook until this design is reviewed and approved via `touch workspace/designs/design_<task>.approved`.

## 1. Output Tables & Grain
- Table name(s), primary key(s), row meaning, and contract file(s) in `specs/contracts/`.

## 2. GSDM Semantic Interpretation
- How `federal_action_obligation` (transaction delta), `action_type_code` (`NULL` base vs `'M'` admin vs `'E'/'F'` termination), `period_of_performance_current_end_date`, `entity_xwalk`, `code_master_scd`, and `subawards` (1:N pre-aggregation) are handled.

## 3. Pipeline Stage DAG
1. Stage 1: ...
2. Stage 2: ...

## 4. Boundary Conditions & Tie-Breakers
| Rule | Exact Inequality / Boundary | Tie-Break Order |
| :--- | :--- | :--- |
| Gap tolerance | `<= 30 days` | ... |
| Washout window | `[t0 - 180, t0)` (excludes `t0`) | ... |
| Same-day event priority | `OUTCOME > COMPETING > ARTIFICIAL_CENSOR > LOSS_TO_FOLLOWUP > ADMIN_CENSOR` | ... |

## 5. Spec-vs-Profile Contradiction Audit (Open Questions for Human)
Compare `specs/task_<TASK>_spec.md` assumptions against `specs/profile_dev.json`:
1. `[Found discrepancy or "None observed"]`

## 6. Track B Test Plan (7-Category Matrix)
- [ ] 1. Happy path
- [ ] 2. Boundary +/- 1 & calendar (29/30/31d, Day 180, leap year)
- [ ] 3. NULL 3-valued logic, zero-div, 0-row cohort
- [ ] 4. Dirty data -> `audit_quarantine`
- [ ] 5. Temporal Point-in-Time & M&A transitions
- [ ] 6. Multi-collision & composite exclusion (Attrition)
- [ ] 7. Conservation & cross-table parity + Metamorphic PIT-leak / shuffle tests
