"""Metrics Repository (Deequ), Drift Detection (TFDV), and BigDiffy / compare_all_columns."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from scipy.spatial.distance import jensenshannon

from harness.config import METRICS_REPO_DIR


def save_metrics_snapshot(task: str, table: str, metrics: dict[str, Any]) -> Path:
    """Persist run metrics to the Metrics Repository for historical anomaly checks."""
    METRICS_REPO_DIR.mkdir(parents=True, exist_ok=True)
    path = METRICS_REPO_DIR / f"{task}_{table}_history.jsonl"
    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        "task": task,
        "table": table,
        "metrics": metrics,
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")
    return path


def check_relative_rate_of_change(
    task: str,
    table: str,
    current_metrics: dict[str, float],
    max_change_ratio: float = 0.5,
) -> list[dict[str, Any]]:
    """Compare current scalar metrics against the previous run (Deequ RelativeRateOfChange)."""
    path = METRICS_REPO_DIR / f"{task}_{table}_history.jsonl"
    if not path.exists():
        return []
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return []
    prev = json.loads(lines[-1]).get("metrics", {})
    alerts: list[dict[str, Any]] = []
    for key, cur_val in current_metrics.items():
        if key not in prev or prev[key] in (None, 0) or cur_val is None:
            continue
        prev_val = float(prev[key])
        cur_f = float(cur_val)
        rel = abs(cur_f - prev_val) / max(abs(prev_val), 1e-9)
        if rel > max_change_ratio:
            alerts.append(
                {
                    "metric": key,
                    "previous": prev_val,
                    "current": cur_f,
                    "relative_change": round(rel, 4),
                    "threshold": max_change_ratio,
                }
            )
    return alerts


def categorical_l_infinity(dist_a: dict[str, float], dist_b: dict[str, float]) -> float:
    """Compute L-infinity distance between two normalized categorical distributions (TFDV)."""
    keys = set(dist_a) | set(dist_b)
    if not keys:
        return 0.0
    return max(abs(dist_a.get(k, 0.0) - dist_b.get(k, 0.0)) for k in keys)


def numeric_js_divergence(values_a: np.ndarray, values_b: np.ndarray, bins: int = 20) -> float:
    """Compute Jensen-Shannon divergence between two numeric arrays (TFDV)."""
    a = values_a[~np.isnan(values_a)]
    b = values_b[~np.isnan(values_b)]
    if len(a) == 0 or len(b) == 0:
        return 0.0
    lo = float(min(a.min(), b.min()))
    hi = float(max(a.max(), b.max()))
    if math.isclose(lo, hi):
        return 0.0
    edges = np.linspace(lo, hi, bins + 1)
    hist_a, _ = np.histogram(a, bins=edges)
    hist_b, _ = np.histogram(b, bins=edges)
    p = hist_a / max(hist_a.sum(), 1)
    q = hist_b / max(hist_b.sum(), 1)
    dist = float(jensenshannon(p, q))
    return 0.0 if math.isnan(dist) else round(dist * dist, 6)


def compare_all_columns_bigdiffy(
    con: duckdb.DuckDBPyConnection,
    oracle_parquet: Path,
    candidate_parquet: Path,
    primary_key: list[str],
    numeric_tol: float = 0.01,
) -> dict[str, Any]:
    """Perform dbt-audit-helper compare_all_columns + Spotify BigDiffy pairwise statistical diff.

    Returns 4-way classification per column (perfect_match / both_null / missing_one_side / mismatch)
    plus numeric difference distribution (max_abs_diff, median_abs_diff).
    """
    o_sql = f"read_parquet('{oracle_parquet.as_posix()}')"
    c_sql = f"read_parquet('{candidate_parquet.as_posix()}')"

    o_desc = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM {o_sql}").fetchall()}
    c_desc = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM {c_sql}").fetchall()}

    missing_cols = sorted(set(o_desc) - set(c_desc))
    extra_cols = sorted(set(c_desc) - set(o_desc))
    common_cols = [c for c in o_desc if c in c_desc and c not in primary_key]

    join_cond = " AND ".join(f'o."{k}" = c."{k}"' for k in primary_key)
    o_pk_notnull = f'o."{primary_key[0]}" IS NOT NULL'
    c_pk_notnull = f'c."{primary_key[0]}" IS NOT NULL'

    pk_stats = con.execute(
        f"""
        WITH o AS (SELECT * FROM {o_sql}),
             c AS (SELECT * FROM {c_sql})
        SELECT
            COUNT(*) FILTER (WHERE {o_pk_notnull} AND {c_pk_notnull}) AS matched_keys,
            COUNT(*) FILTER (WHERE {o_pk_notnull} AND NOT ({c_pk_notnull})) AS missing_in_candidate,
            COUNT(*) FILTER (WHERE NOT ({o_pk_notnull}) AND {c_pk_notnull}) AS extra_in_candidate,
            COUNT(*) AS union_keys
        FROM o FULL OUTER JOIN c ON {join_cond}
        """
    ).fetchone()

    matched_keys, missing_rows, extra_rows, union_keys = [int(x) for x in pk_stats]
    pk_match_rate = matched_keys / union_keys if union_keys > 0 else 1.0

    col_reports: dict[str, Any] = {}
    all_columns_exact = (
        len(missing_cols) == 0 and missing_rows == 0 and extra_rows == 0
    )

    for col in common_cols:
        dtype = o_desc[col].upper()
        is_num = any(tok in dtype for tok in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "NUMERIC"))
        if is_num:
            match_expr = f'ABS(CAST(o."{col}" AS DOUBLE) - CAST(c."{col}" AS DOUBLE)) <= {numeric_tol}'
            diff_expr = f'ABS(CAST(o."{col}" AS DOUBLE) - CAST(c."{col}" AS DOUBLE))'
        else:
            match_expr = f'o."{col}" = c."{col}"'
            diff_expr = "NULL"

        row = con.execute(
            f"""
            WITH o AS (SELECT * FROM {o_sql}),
                 c AS (SELECT * FROM {c_sql})
            SELECT
                COUNT(*) FILTER (WHERE o."{col}" IS NOT NULL AND c."{col}" IS NOT NULL AND {match_expr}) AS perfect_match,
                COUNT(*) FILTER (WHERE o."{col}" IS NULL AND c."{col}" IS NULL) AS both_null,
                COUNT(*) FILTER (WHERE (o."{col}" IS NULL) != (c."{col}" IS NULL)) AS one_side_null,
                COUNT(*) FILTER (WHERE o."{col}" IS NOT NULL AND c."{col}" IS NOT NULL AND NOT ({match_expr})) AS value_mismatch,
                MAX({diff_expr}) AS max_abs_diff,
                MEDIAN({diff_expr}) AS median_abs_diff
            FROM o INNER JOIN c ON {join_cond}
            """
        ).fetchone()
        perfect, both_null, one_null, mismatch, max_diff, med_diff = row
        denom = max(matched_keys, 1)
        exact_rate = (int(perfect) + int(both_null)) / denom
        if int(one_null) > 0 or int(mismatch) > 0:
            all_columns_exact = False
        col_reports[col] = {
            "exact_match_rate": round(exact_rate, 6),
            "perfect_match": int(perfect),
            "both_null": int(both_null),
            "one_side_null": int(one_null),
            "value_mismatch": int(mismatch),
            "max_abs_diff": float(max_diff) if max_diff is not None else None,
            "median_abs_diff": float(med_diff) if med_diff is not None else None,
        }

    return {
        "schema_missing_columns": missing_cols,
        "schema_extra_columns": extra_cols,
        "primary_key": primary_key,
        "matched_keys": matched_keys,
        "missing_in_candidate": missing_rows,
        "extra_in_candidate": extra_rows,
        "pk_match_rate": round(pk_match_rate, 6),
        "all_exact": all_columns_exact,
        "columns": col_reports,
    }
