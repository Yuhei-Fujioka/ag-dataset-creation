"""Shared Track B synthetic micro-fixture builder & metamorphic test helpers.

Agents use these helpers to build small (5-20 row) hand-calculated GSDM input tables
in tmp_path without ever touching Vault raw data.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

PRIME_SCHEMA = pa.schema(
    [
        ("contract_transaction_unique_key", pa.string()),
        ("generated_unique_award_id", pa.string()),
        ("parent_award_id", pa.string()),
        ("modification_number", pa.string()),
        ("action_date", pa.date32()),
        ("action_type_code", pa.string()),
        ("federal_action_obligation", pa.float64()),
        ("type_of_contract_pricing", pa.string()),
        ("period_of_performance_start_date", pa.date32()),
        ("period_of_performance_current_end_date", pa.date32()),
        ("recipient_uei", pa.string()),
        ("recipient_parent_uei", pa.string()),
        ("naics_code", pa.string()),
        ("product_or_service_code", pa.string()),
        ("awarding_agency_code", pa.string()),
    ]
)

SUBAWARD_SCHEMA = pa.schema(
    [
        ("subaward_unique_key", pa.string()),
        ("prime_award_unique_key", pa.string()),
        ("subaward_action_date", pa.date32()),
        ("subaward_amount", pa.float64()),
        ("subawardee_uei", pa.string()),
    ]
)

XWALK_SCHEMA = pa.schema(
    [
        ("source_uei", pa.string()),
        ("canonical_entity_id", pa.string()),
        ("effective_from", pa.date32()),
        ("effective_to", pa.date32()),
        ("change_reason", pa.string()),
    ]
)

CODE_MASTER_SCHEMA = pa.schema(
    [
        ("naics_2digit", pa.string()),
        ("sector_group", pa.string()),
        ("risk_weight", pa.float64()),
        ("valid_from", pa.date32()),
        ("valid_to", pa.date32()),
    ]
)


def _write_rows(path: Path, schema: pa.Schema, rows: list[dict[str, Any]]) -> None:
    cols = {f.name: [r.get(f.name) for r in rows] for f in schema}
    table = pa.table(cols, schema=schema)
    pq.write_table(table, path)


@pytest.fixture
def make_gsdm_fixture(tmp_path: Path):
    """Factory creating a minimal 4-table GSDM Parquet fixture directory for Track B unit tests."""

    def _factory(
        prime_rows: list[dict[str, Any]],
        subaward_rows: list[dict[str, Any]] | None = None,
        xwalk_rows: list[dict[str, Any]] | None = None,
        code_master_rows: list[dict[str, Any]] | None = None,
        subdir: str = "input",
    ) -> Path:
        in_dir = tmp_path / subdir
        in_dir.mkdir(parents=True, exist_ok=True)
        _write_rows(in_dir / "prime_contracts.parquet", PRIME_SCHEMA, prime_rows)
        _write_rows(in_dir / "subawards.parquet", SUBAWARD_SCHEMA, subaward_rows or [])
        _write_rows(in_dir / "entity_xwalk.parquet", XWALK_SCHEMA, xwalk_rows or [])
        _write_rows(in_dir / "code_master_scd.parquet", CODE_MASTER_SCHEMA, code_master_rows or [])
        return in_dir

    return _factory


def read_parquet_dicts(path: Path) -> list[dict[str, Any]]:
    con = duckdb.connect(":memory:")
    cur = con.execute(f"SELECT * FROM read_parquet('{path.as_posix()}')")
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    con.close()
    return rows
