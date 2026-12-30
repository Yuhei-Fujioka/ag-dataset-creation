"""Safe k-anonymity aggregate statistics engine (zero raw rows exposed)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import duckdb

from harness.config import MIN_CELL_COUNT, get_dev_data_dir

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_METRICS = {"count", "null_rate", "min", "max", "sum", "mean", "quantiles"}
_ALLOWED_TABLES = {"prime_contracts", "subawards", "code_master_scd", "entity_xwalk"}


def _safe_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"Unsafe identifier rejected: {name!r}")
    return f'"{name}"'


def run_safe_stats_query(
    query_spec: dict[str, Any],
    data_dir: Path | None = None,
    min_cell_count: int = MIN_CELL_COUNT,
) -> dict[str, Any]:
    """Execute a strictly whitelisted aggregate query with k-anonymity masking.

    Example query_spec:
    {
      "table": "prime_contracts",
      "column": "federal_action_obligation",
      "group_by": ["action_type_code"],
      "metrics": ["count", "null_rate", "quantiles"]
    }
    """
    base_dir = data_dir or get_dev_data_dir()
    table = str(query_spec.get("table", ""))
    if table not in _ALLOWED_TABLES:
        raise ValueError(f"Table {table!r} not in allowed tables: {sorted(_ALLOWED_TABLES)}")

    parquet_path = base_dir / f"{table}.parquet"
    if not parquet_path.exists():
        raise FileNotFoundError(f"Dev table parquet not found for table {table!r}")

    metrics = query_spec.get("metrics", ["count"])
    if not isinstance(metrics, list) or not metrics:
        raise ValueError("metrics must be a non-empty list")
    bad_metrics = set(metrics) - _ALLOWED_METRICS
    if bad_metrics:
        raise ValueError(f"Unsupported metrics: {sorted(bad_metrics)}")

    group_by = query_spec.get("group_by", [])
    if not isinstance(group_by, list) or len(group_by) > 2:
        raise ValueError("group_by must be a list of at most 2 columns")

    col = query_spec.get("column")
    con = duckdb.connect(":memory:")
    rel_sql = f"read_parquet('{parquet_path.as_posix()}')"
    valid_cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {rel_sql}").fetchall()}

    for g in group_by:
        if g not in valid_cols:
            raise ValueError(f"Unknown group_by column: {g!r}")
    if col is not None and col not in valid_cols:
        raise ValueError(f"Unknown target column: {col!r}")

    select_parts: list[str] = [_safe_ident(g) for g in group_by]
    select_parts.append("COUNT(*) AS _cell_count")

    if col is not None:
        qcol = _safe_ident(col)
        if "null_rate" in metrics:
            select_parts.append(f"ROUND(AVG(CASE WHEN {qcol} IS NULL THEN 1.0 ELSE 0.0 END), 6) AS null_rate")
        if "min" in metrics:
            select_parts.append(f"MIN({qcol}) AS min_val")
        if "max" in metrics:
            select_parts.append(f"MAX({qcol}) AS max_val")
        if "sum" in metrics:
            select_parts.append(f"SUM(CAST({qcol} AS DOUBLE)) AS sum_val")
        if "mean" in metrics:
            select_parts.append(f"AVG(CAST({qcol} AS DOUBLE)) AS mean_val")
        if "quantiles" in metrics:
            select_parts.append(
                f"QUANTILE_CONT(CAST({qcol} AS DOUBLE), [0.05, 0.25, 0.5, 0.75, 0.95]) AS quantiles"
            )

    group_clause = ""
    order_clause = "ORDER BY _cell_count DESC"
    if group_by:
        group_cols = ", ".join(_safe_ident(g) for g in group_by)
        group_clause = f"GROUP BY {group_cols}"

    sql = f"SELECT {', '.join(select_parts)} FROM {rel_sql} {group_clause} {order_clause} LIMIT 50"
    cur = con.execute(sql)
    col_names = [d[0] for d in cur.description]
    raw_rows = cur.fetchall()
    con.close()

    masked_rows: list[dict[str, Any]] = []
    suppressed_cells = 0
    for r in raw_rows:
        row_dict = dict(zip(col_names, r, strict=True))
        cnt = int(row_dict["_cell_count"])
        if cnt < min_cell_count:
            suppressed_cells += 1
            continue
        # Never leak raw individual values via min/max on low-cardinality or string keys
        if col is not None and ("min_val" in row_dict or "max_val" in row_dict):
            for k in ("min_val", "max_val"):
                if k in row_dict and isinstance(row_dict[k], str):
                    row_dict[k] = "[MASKED_STRING]"
        masked_rows.append(row_dict)

    return {
        "table": table,
        "column": col,
        "group_by": group_by,
        "min_cell_count": min_cell_count,
        "suppressed_small_cells": suppressed_cells,
        "rows": masked_rows,
    }
