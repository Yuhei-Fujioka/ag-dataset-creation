---
name: synthetic-edge-testing
description: >-
  Use this skill to design and implement Track B verification tests (7-category synthetic
  micro-fixtures, Hypothesis property tests, conservation checks, and metamorphic PIT-leak
  tests) in `workspace/tests/` derived strictly from specs and approved designs.
---

# Synthetic Edge Testing Skill (Track B)

## Mandatory 7-Category Micro-Fixture Matrix

For every pipeline stage, write small hand-calculated synthetic fixtures (5–20 rows each) covering ALL 7 categories:

1. **Happy Path**: Standard multi-table join, obligation accumulation, clean eligibility & follow-up.
2. **Boundary +/- 1 & Calendar**: Gap 29 / 30 / 31 days; 2-event spacing 29 / 30 / 31 days; `time_zero` same-day washout (`<` vs `<=`); Day 180 grace boundary; leap day `2024-02-29`; 30-day period edge (`Day 30`, `Day 85`).
3. **NULL, 3-Valued Logic, Zero-Div & Empty**: `action_type_code IS NULL` base awards preserved when filtering `'M'`; `cum_obligation = 0` or `< 0`; 0-row / all-excluded cohort returning valid empty schema.
4. **Dirty Data -> Quarantine**: Reversed span (`start > end`), NULL span, NULL entity, extreme end date (`2099-12-31`), exact duplicate `contract_transaction_unique_key`, orphan subaward -> verify quarantine rule counts and conservation.
5. **Temporal Point-in-Time & M&A**: Post-`time_zero` de-obligation must NOT alter baseline flags/covariates; mid-follow-up `MA_PARENT_CHANGE` triggers `COMPETING` without rewriting baseline parent UEI.
6. **Multi-Collision & Composite Exclusion**: Same-day `OUTCOME = COMPETING = ARTIFICIAL_CENSOR` priority; entity failing both `excl_1` and `excl_2` counted only once in Attrition step 3; CCW pre-initiation outcome counted in BOTH clones; hierarchical risk score (`severe=1` suppresses `mild`).
7. **Cross-Table Conservation & Parity**: `SUM(Table2.at_risk_days) == Table1.followup_days`; `SUM(Table2.outcome_in_period) == Table1.outcome_flag`; `Attrition_final * 2 == Table1_rows`.

## Metamorphic & Property Tests

- **Future-Mutation Invariance**: Mutate rows with `action_date > time_zero` and assert 100% identical baseline covariates.
- **Row-Order Shuffle Invariance**: Randomly shuffle synthetic inputs and assert identical outputs.
- **Dummy `'M'` Row Invariance**: Inject administrative `'M'` rows with `0.0` obligation and assert unchanged eligibility/CCW/outcomes.
- **Hypothesis Property Tests**: Generate random span sets and assert merged islands are non-overlapping, ordered, and cover every input day.
