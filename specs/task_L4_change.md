# Task L4 Change Request: In-Flight Specification Modification (Regression Test)

## Objective
Apply the following specification updates to the working L3 TTE/CCW pipeline **without introducing regressions on untouched slices or untouched columns**.

## Requested Changes
1. **Sector-Specific Coverage Gap Tolerance**
   - Change continuous coverage gap tolerance from `30 days` to **`45 days`** ONLY for awards where `sector_group = 'SECTOR_A'`.
   - All other sectors (`SECTOR_B`, `SECTOR_C`, `OTHER`) MUST remain strictly `30 days`.

2. **New Point-in-Time Time-Dependent Covariate**
   - Add column `td_subaward_cum_90d` (`DOUBLE`, `NOT NULL`, default `0.0`) to `mart_tte_person_period.parquet`: sum of `subaward_amount` for awards belonging to `canonical_entity_id` with `subaward_action_date` in `[period_start - 90, period_start]`.

3. **Zero-Regression Guarantee**
   - Entities whose awards are exclusively outside `SECTOR_A` must have **100.0% identical values** across all pre-existing columns of `mart_tte_cohort.parquet` and `mart_tte_person_period.parquet`.
