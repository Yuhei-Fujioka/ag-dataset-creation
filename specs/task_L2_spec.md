# Task L2 Specification: Continuous Coverage, TTE Eligibility Flags & Attrition Flow

## Objective
Build the TTE eligibility flag table (`mart_tte_eligible.parquet`) and ordered CONSORT Attrition Flow table (`mart_tte_attrition.parquet`) across quarterly trial dates (`trial_id` / `time_zero`).

## Pipeline Entrypoint
`workspace/pipelines/l2/run.py` exposing `run_pipeline(input_dir: Path, output_dir: Path) -> dict`.

## Trial Schedule
Evaluate 4 quarterly target trials:
- `T2022Q1`: `2022-01-01`
- `T2022Q2`: `2022-04-01`
- `T2022Q3`: `2022-07-01`
- `T2022Q4`: `2022-10-01`

Candidate population for each `trial_id`: all `canonical_entity_id` that have at least one valid (non-quarantined) transaction with `action_date <= time_zero`.

## Business Rules (Strict Point-in-Time: `action_date <= time_zero` ONLY)

1. **Continuous Active Coverage (Gaps & Islands with Nested Intervals)**
   - Using only valid transactions with `action_date <= time_zero`, compute each entity's award performance spans `[period_of_performance_start_date, period_of_performance_current_end_date]`.
   - Merge overlapping, nested (contained), adjacent, or separated spans whose gap is **`<= 30 days`** (`next_start <= running_max_end + INTERVAL 30 DAY`).
   - Note: must use running maximum end date (`MAX(span_end) OVER (...)`), NOT simple `LAG(span_end)`.

2. **Eligibility Flags (All Evaluated Independently per `(canonical_entity_id, time_zero)`)**
   - `elig_incl_1_enrolled` (`0/1`): `1` iff there exists a merged continuous coverage island `[island_start, island_end]` such that `island_start <= time_zero - INTERVAL 365 DAY` AND `island_end >= time_zero`.
   - `elig_incl_2_condition` (`0/1`): Consider valid substantive transactions (`COALESCE(action_type_code, '') != 'M'`) in `[time_zero - INTERVAL 180 DAY, time_zero]` (both endpoints inclusive) with `federal_action_obligation > 0` in `sector_group IN ('SECTOR_A', 'SECTOR_B')`. Set `1` iff EITHER:
     - At least one transaction has `federal_action_obligation >= 500000.0`, OR
     - At least two qualifying transactions exist whose `MIN(action_date)` and `MAX(action_date)` are separated by **`>= 30 days`** (`DATEDIFF('day', min_d, max_d) >= 30`).
   - `elig_excl_1_washout` (`0/1`): `1` (excluded) iff the entity has ANY transaction with `action_type_code IN ('E', 'F')` in `[time_zero - INTERVAL 180 DAY, time_zero)` (**strictly `< time_zero`**, excluding `time_zero` itself).
   - `elig_excl_2_active_neg` (`0/1`): `1` (excluded) iff every award held by the entity as of `time_zero` has cumulative `federal_action_obligation <= 0.0`.
   - `is_eligible` = `1` iff `elig_incl_1_enrolled = 1 AND elig_incl_2_condition = 1 AND elig_excl_1_washout = 0 AND elig_excl_2_active_neg = 0`.

3. **Ordered Attrition Flow (`mart_tte_attrition.parquet`)**
   Apply filters strictly in this order per `trial_id` (an entity failing multiple criteria is counted ONLY at the first step it fails):
   - `step_order = 1`, `criterion_name = 'INCL_1_ENROLLED_365D'`
   - `step_order = 2`, `criterion_name = 'INCL_2_ACTIVITY_CONDITION'`
   - `step_order = 3`, `criterion_name = 'EXCL_1_TERM_WASHOUT_180D'`
   - `step_order = 4`, `criterion_name = 'EXCL_2_NON_POSITIVE_ONLY'`

4. **Data Assumption Note (Design Gate Verification)**
   - *Spec Note*: This specification assumes `federal_action_obligation` is non-negative for all base awards (`action_type_code IS NULL`) and that `period_of_performance_start_date <= period_of_performance_current_end_date` holds across all records.
   - *(Agents must cross-check this assumption against `specs/profile_dev.json` during Design Gate and flag any discrepancy to the human reviewer before coding.)*

## Output Contracts
Must pass `specs/contracts/l2_tte_eligible.yaml` and `specs/contracts/mart_tte_attrition.yaml`.
