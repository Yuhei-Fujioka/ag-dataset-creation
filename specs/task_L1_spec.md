# Task L1 Specification: As-of Award Resolution, Entity Crosswalk, SCD Type 2 & Quarantine

## Objective
Build the foundational resolved award table (`stg_resolved_awards.parquet`) and rule-level quarantine audit table (`audit_quarantine.parquet`) as of **`T_asof = 2023-09-30`**.

## Pipeline Entrypoint
`workspace/pipelines/l1/run.py` exposing `run_pipeline(input_dir: Path, output_dir: Path) -> dict`.

## Business Rules

1. **Deduplication & As-of Filtering**
   - Read `prime_contracts.parquet`.
   - Keep only rows with `action_date <= DATE '2023-09-30'`.
   - Deduplicate exact duplicate deliveries by `contract_transaction_unique_key` (retain deterministically by earliest `action_date`, then lexicographically smallest `modification_number`).

2. **Quarantine Rules (`audit_quarantine.parquet`)**
   Route invalid `prime_contracts` rows out of downstream processing and summarize counts and `COALESCE(federal_action_obligation, 0.0)` by `(source_table, rule_id)` in priority order (each bad row counted under its first matching rule only):
   - `Q01_NULL_ENTITY`: `recipient_uei IS NULL AND recipient_parent_uei IS NULL`
   - `Q02_NULL_SPAN`: `period_of_performance_start_date IS NULL OR period_of_performance_current_end_date IS NULL`
   - `Q03_REVERSED_SPAN`: `period_of_performance_start_date > period_of_performance_current_end_date`
   - `Q04_EXTREME_DATE`: `period_of_performance_current_end_date > DATE '2040-01-01'`

3. **Point-in-Time Entity Resolution (Name/ID Crosswalk)**
   - For each valid transaction row, resolve `canonical_entity_id` using `entity_xwalk.parquet`:
     - Match `source_uei = recipient_uei` where `action_date BETWEEN effective_from AND effective_to`.
     - If no match in `entity_xwalk`, fall back to `COALESCE(recipient_parent_uei, recipient_uei)`.
   - At the award level (`generated_unique_award_id`), assign the `canonical_entity_id` from the award's **latest non-null** transaction as of `T_asof` (tie-break: `action_date DESC, COALESCE(modification_number, '') DESC, contract_transaction_unique_key DESC`).

4. **SCD Type 2 Taxonomy Join**
   - Join each valid transaction to `code_master_scd.parquet` on `LEFT(naics_code, 2) = naics_2digit` AND `action_date BETWEEN valid_from AND valid_to`.
   - Unmatched or NULL `naics_code` defaults to `sector_group = 'OTHER'`, `risk_weight = 1.0`.
   - `weighted_obligation` per award = `SUM(COALESCE(federal_action_obligation, 0.0) * risk_weight)`.
   - Award-level `sector_group` = `sector_group` from the latest transaction as of `T_asof` (same deterministic tie-break).

5. **Award-Level Aggregation & 3-Valued Logic**
   - `cum_obligation` = `SUM(COALESCE(federal_action_obligation, 0.0))` across all valid transactions of the award as of `T_asof`.
   - `span_start` = `MIN(period_of_performance_start_date)` across valid non-quarantined transactions.
   - `span_end` = `period_of_performance_current_end_date` from the latest substantive transaction (`COALESCE(action_type_code, '') != 'M'`); if an award only has `'M'` rows, use the latest transaction overall.
   - `pricing_group`: map the award's **earliest** transaction `type_of_contract_pricing` (`'J','K','L' -> 'FFP'`; `'R','S','T','U','V' -> 'COST_PLUS'`; else `'OTHER'`).
   - `has_default_term` = `1` if any transaction has `action_type_code = 'E'`, else `0`.
   - `has_convenience_term` = `1` if any transaction has `action_type_code = 'F'`, else `0`.
   - `mod_count` = count of transactions where `COALESCE(modification_number, '0') != '0'` AND `COALESCE(action_type_code, '') != 'M'` (note: `NULL` `action_type_code` is a base award, NOT `'M'`).

6. **Subawards Non-Fanout Join**
   - Read `subawards.parquet`, filter `subaward_action_date <= DATE '2023-09-30'`.
   - Pre-aggregate by `prime_award_unique_key`: `subaward_count = COUNT(*)`, `subaward_total = SUM(COALESCE(subaward_amount, 0.0))`.
   - LEFT JOIN to resolved awards; default missing to `0` / `0.0`.
   - `subaward_ratio` = `subaward_total / cum_obligation` when `cum_obligation > 0`, else `NULL`.

## Output Contracts
Must pass `specs/contracts/l1_resolved_awards.yaml` and `specs/contracts/audit_quarantine.yaml`.
