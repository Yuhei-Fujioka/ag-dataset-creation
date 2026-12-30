# Task L3 Specification: Full TTE/CCW Cohort, Person-Period Expansion & Positive Control

## Objective
Build the complete 4-table TTE/CCW analytical dataset for **Federal Vendor Market Survival** plus the auxiliary **Positive Control** dataset (`Cost-Plus vs FFP +25% Cost Overrun`):
1. `mart_tte_cohort.parquet` (Person-Trial-Clone)
2. `mart_tte_person_period.parquet` (30-day Person-Period vertical expansion with PIT time-dependent covariates)
3. `mart_tte_attrition.parquet` (Ordered CONSORT Attrition Flow)
4. `audit_quarantine.parquet` (Rule-level anomaly quarantine summary)
5. `mart_positive_control.parquet` (Auxiliary Positive Control: Cost-Plus vs FFP `+25%` cost overrun survival)

## Pipeline Entrypoint
`workspace/pipelines/l3/run.py` exposing `run_pipeline(input_dir: Path, output_dir: Path) -> dict`.

---

## Part A: Vendor Market Survival TTE / Clone-Censor-Weight (Tables 1–4)

### 1. Eligibility & Cloning
- Use the L2 eligibility criteria across trials `T2022Q1..T2022Q4` (`time_zero` values), keeping `is_eligible = 1`.
- Further require **single-agency/single-active-award baseline** at `time_zero` (for clean CCW strategy comparison, or evaluate diversification relative to baseline agency count at `time_zero`): define **`diversification_event_date`** as the earliest `action_date` strictly in `(time_zero, time_zero + INTERVAL 180 DAY]` where the entity either acquires a **new** `generated_unique_award_id` from a **different `awarding_agency_code`** than held at `time_zero`, OR reaches `>= 2` distinct active awards with positive obligation.
- **Clone** every eligible `(canonical_entity_id, time_zero)` into 2 rows:
  - `clone_arm = 'DIVERSIFY_180D'` (Strategy: diversify within 180-day grace period `[time_zero, time_zero + 180]`)
  - `clone_arm = 'STAY_SINGLE'` (Strategy: do NOT diversify during 180-day grace period)

### 2. Artificial Censoring (CCW)
- For `clone_arm = 'DIVERSIFY_180D'`:
  - If `diversification_event_date IS NULL` (never diversified within 180 days): `artificial_censor_date = time_zero + INTERVAL 180 DAY`.
  - Otherwise: `artificial_censor_date = NULL`.
- For `clone_arm = 'STAY_SINGLE'`:
  - If `diversification_event_date IS NOT NULL`: `artificial_censor_date = diversification_event_date`.
  - Otherwise: `artificial_censor_date = NULL`.
- `artificial_censor_flag = 1` iff `end_reason = 'ARTIFICIAL_CENSOR'`.

### 3. Follow-up Window, Outcome & Competing Events (`(time_zero, time_zero + 365]`)
Administrative cutoff date: `ADMIN_CUTOFF = DATE '2024-09-30'`.
For each clone, determine candidate end dates in `(time_zero, MIN(time_zero + 365, ADMIN_CUTOFF)]`:
- `outcome_date` (**Market Exit**): earliest date `d > time_zero` where the entity's merged continuous coverage (30-day gap tolerance, computed using all valid spans known up to `d`) **terminates** (`island_end + INTERVAL 31 DAY`), OR earliest `action_type_code = 'E'` (Terminate for Default) date `d > time_zero` — whichever comes first.
- `competing_date`: earliest `effective_from > time_zero` in `entity_xwalk` where `change_reason = 'MA_PARENT_CHANGE'`.
- `artificial_censor_date`: from Rule 2 above.
- `admin_censor_date`: `LEAST(time_zero + INTERVAL 365 DAY, DATE '2024-09-30')`.

Select `followup_end_date = LEAST(outcome_date, competing_date, artificial_censor_date, admin_censor_date)` (ignoring NULLs) and `followup_days = DATEDIFF('day', time_zero, followup_end_date)`.
**Same-day tie-break priority (strict)**:
`OUTCOME > COMPETING > ARTIFICIAL_CENSOR > LOSS_TO_FOLLOWUP > ADMIN_CENSOR`.
*(Note: pre-initiation outcomes occurring before `diversification_event_date` and before `time_zero + 180` are counted as `OUTCOME` in **both** clones — eliminating immortal time bias!)*

### 4. Baseline Covariates (Strict Point-in-Time: `action_date <= time_zero` ONLY)
- `cov_prior_oblig_180d`: `SUM(COALESCE(federal_action_obligation, 0.0))` in `[time_zero - 180, time_zero]`.
- `cov_deob_mild` (`0/1`): `1` if in `[time_zero - 365, time_zero]`, total negative obligations (`ABS(SUM(neg))`) is `>= 10%` and `< 30%` of total positive obligations (when positive > 0).
- `cov_deob_severe` (`0/1`): `1` if `>= 30%` of total positive obligations OR any `'F'` convenience termination in `[time_zero - 365, time_zero]`.
- `cov_risk_score` (**Hierarchical Mutually Exclusive Rule — CCI pattern**):
  - `cov_deob_severe = 1` contributes `+3.0` AND suppresses `cov_deob_mild` (do NOT double-count mild).
  - Else `cov_deob_mild = 1` contributes `+1.0`.
  - Plus `cov_subaward_gt50pct * 1.0`.
- `cov_subaward_gt50pct` (`0/1`): `1` if pre-aggregated Subawards (`subaward_action_date <= time_zero`) divided by `cov_prior_oblig_180d` > `0.5` (when denominator > 0).
- `cov_primary_sector`: mode of `sector_group` across transactions in `[time_zero - 365, time_zero]` (tie-break: highest sum obligation, then latest `action_date`, then alphabetical `'SECTOR_A' < 'SECTOR_B' < 'SECTOR_C' < 'OTHER'`).

### 5. Person-Period Vertical Expansion (`mart_tte_person_period.parquet`)
- Expand each clone row from `time_zero` to `followup_end_date` in fixed **30-day periods** (`period_idx = 1, 2, ..., CEIL(GREATEST(followup_days, 1) / 30.0)`):
  - `period_start = time_zero + INTERVAL ((period_idx - 1) * 30) DAY`
  - `period_end = LEAST(time_zero + INTERVAL (period_idx * 30) DAY, followup_end_date)`
  - `at_risk_days = DATEDIFF('day', period_start, period_end)` (ensuring `SUM(at_risk_days) == followup_days` across every clone!).
- Period event flags (`0/1`):
  - `diversified_in_period`: `1` if `actual_diversify_date` falls in `(period_start, period_end]`.
  - `artificial_censored_in_period`: `1` if `end_reason = 'ARTIFICIAL_CENSOR'` AND `period_end = followup_end_date`.
  - `outcome_in_period`: `1` if `outcome_flag = 1` AND `period_end = followup_end_date`.
- **Time-Dependent Covariates (Strict PIT as of `period_start`: `action_date <= period_start` ONLY)**:
  - `td_cum_oblig_90d`: sum of obligations in `[period_start - 90, period_start]`.
  - `td_deob_count_90d`: count of negative obligation transactions (`federal_action_obligation < 0`) in `[period_start - 90, period_start]`.
  - `td_active_contract_count`: count of distinct awards with `span_start <= period_start <= span_end` known as of `period_start`.

---

## Part B: Auxiliary Positive Control (`mart_positive_control.parquet`)
- Unit of analysis: valid awards (`generated_unique_award_id`) with initial base award (`modification_number IN ('0', '') OR action_type_code IS NULL`) having `base_obligation >= 50000.0` and initial `pricing_group IN ('FFP', 'COST_PLUS')` (fixed at initial transaction).
- Follow each award up to 730 days from `base_action_date` (capped at `2024-09-30`).
- `overrun_flag = 1` and `overrun_date` = earliest `action_date > base_action_date` where cumulative `federal_action_obligation >= 1.25 * base_obligation`.
- `followup_days = DATEDIFF('day', base_action_date, COALESCE(overrun_date, LEAST(base_action_date + 730, DATE '2024-09-30')))`.

## Output Contracts
Must pass all 5 contracts in `specs/contracts/` plus Track B Face Validity Gate.
