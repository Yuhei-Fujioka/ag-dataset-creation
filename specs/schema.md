# Dataset Schema & GSDM Column Dictionary (`specs/schema.md`)

All input tables follow the **Governmentwide Spending Data Model (GSDM)** / **USAspending Data Dictionary** / **FPDS Data Element 12C** definitions. Raw rows live in an isolated Vault and cannot be read directly; use `specs/profile_dev.json` and `harness stats` for aggregate diagnostics.

---

## 1. `prime_contracts` (Transaction-level Prime Award Ledger)

| Column | Type | Nullable | GSDM / FPDS Definition & Semantics |
| :--- | :--- | :---: | :--- |
| `contract_transaction_unique_key` | `VARCHAR` | No | Unique transaction identifier (may contain rare duplicate deliveries in raw data; deduplicate by `(generated_unique_award_id, modification_number, action_date, contract_transaction_unique_key)`). |
| `generated_unique_award_id` | `VARCHAR` | No | System-generated deterministic award key unique across all agencies. Primary join key for award-level aggregation and Subawards. |
| `parent_award_id` | `VARCHAR` | Yes | Parent Indefinite Delivery Vehicle (IDV) identifier, when applicable. |
| `modification_number` | `VARCHAR` | Yes | Agency modification tracker. Base/initial award rows use `'0'` or `NULL`; subsequent modifications use alphanumeric strings (e.g., `'P00001'`). |
| `action_date` | `DATE` | No | Date the transaction action was signed/executed. **All Point-in-Time windows filter strictly on `action_date`.** |
| `action_type_code` | `VARCHAR` | Yes | FPDS 12C Reason for Modification. `NULL` or `''` = Initial Base Award. `'A'` Additional Work, `'B'` Supplemental Agreement (within scope), `'C'` Funding Only Action, `'D'` Change Order, `'E'` **Terminate for Default**, `'F'` **Terminate for Convenience**, `'G'` Exercise an Option, `'M'` **Other Administrative Action** (non-substantive). |
| `federal_action_obligation` | `DOUBLE` | Yes | **Transaction-level obligation delta (USD).** Positive = funding added; negative = de-obligation/cancellation. Cumulative award obligation as of date `T` is `SUM(federal_action_obligation)` over all transactions with `action_date <= T`. |
| `type_of_contract_pricing` | `VARCHAR` | Yes | FPDS pricing type code. Fixed-price (`'J'`, `'K'`, `'L'` -> `FFP`), Cost-reimbursement (`'R'`, `'S'`, `'T'`, `'U'`, `'V'` -> `COST_PLUS`), Other (`'OTHER'`). |
| `period_of_performance_start_date` | `DATE` | Yes | Agreed start date of contract performance. |
| `period_of_performance_current_end_date` | `DATE` | Yes | Active, legally binding end date reflecting exercised options and modifications (distinct from potential end date). |
| `recipient_uei` | `VARCHAR` | Yes | 12-character SAM.gov Unique Entity Identifier for the direct prime contractor. |
| `recipient_parent_uei` | `VARCHAR` | Yes | Ultimate corporate parent UEI registered in SAM.gov (may be NULL or change upon M&A). |
| `naics_code` | `VARCHAR` | Yes | 6-digit NAICS industry classification (`LEFT(naics_code, 2)` = 2-digit sector). |
| `product_or_service_code` | `VARCHAR` | Yes | Federal Product or Service Code (PSC). |
| `awarding_agency_code` | `VARCHAR` | No | 3-digit federal awarding agency identifier. |

---

## 2. `subawards` (Downstream Subaward Pass-Through Table — 1:N to `prime_contracts`)

| Column | Type | Nullable | GSDM Definition |
| :--- | :--- | :---: | :--- |
| `subaward_unique_key` | `VARCHAR` | No | Unique subaward record identifier. |
| `prime_award_unique_key` | `VARCHAR` | No | Foreign key matching `prime_contracts.generated_unique_award_id`. **1:N relationship** — pre-aggregate before joining to prime awards to prevent fan-out. |
| `subaward_action_date` | `DATE` | No | Date the subaward action was executed. |
| `subaward_amount` | `DOUBLE` | Yes | Subaward pass-through dollar amount. |
| `subawardee_uei` | `VARCHAR` | Yes | Sub-recipient UEI. |

---

## 3. `entity_xwalk` (Time-Effective Entity Resolution / M&A Crosswalk — SCD Type 2)

| Column | Type | Nullable | Definition |
| :--- | :--- | :---: | :--- |
| `source_uei` | `VARCHAR` | No | Observed `recipient_uei` or legacy entity ID. |
| `canonical_entity_id` | `VARCHAR` | No | Resolved corporate parent entity ID valid during `[effective_from, effective_to]`. |
| `effective_from` | `DATE` | No | Inclusive start date of mapping validity. |
| `effective_to` | `DATE` | No | Inclusive end date (`'9999-12-31'` if currently active). |
| `change_reason` | `VARCHAR` | No | `'INITIAL'`, `'DUNS_TO_UEI'`, or `'MA_PARENT_CHANGE'` (M&A acquisition / corporate parent change — competing event in TTE follow-up). |

---

## 4. `code_master_scd` (Annual Revision Sector Taxonomy — SCD Type 2)

| Column | Type | Nullable | Definition |
| :--- | :--- | :---: | :--- |
| `naics_2digit` | `VARCHAR` | No | 2-digit NAICS sector code (`LEFT(naics_code, 2)`). |
| `sector_group` | `VARCHAR` | No | Analytical sector grouping (`'SECTOR_A'`, `'SECTOR_B'`, `'SECTOR_C'`, `'OTHER'`). |
| `risk_weight` | `DOUBLE` | No | Time-effective analytical weight applied on `action_date BETWEEN valid_from AND valid_to`. |
| `valid_from` | `DATE` | No | Inclusive effective start date. |
| `valid_to` | `DATE` | No | Inclusive effective end date. |
