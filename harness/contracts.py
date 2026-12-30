"""Declarative YAML Model Contracts & Open Assertions evaluator (dbt-core / DataHub / DQX)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import yaml


@dataclass
class CheckResult:
    rule_id: str
    severity: str  # "error" | "warning"
    passed: bool
    detail: str
    violation_count: int = 0


@dataclass
class ContractReport:
    table_name: str
    passed: bool
    error_count: int
    warning_count: int
    row_count: int
    checks: list[CheckResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_name": self.table_name,
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "row_count": self.row_count,
            "checks": [
                {
                    "rule_id": c.rule_id,
                    "severity": c.severity,
                    "passed": c.passed,
                    "violation_count": c.violation_count,
                    "detail": c.detail,
                }
                for c in self.checks
            ],
        }


def _normalize_duckdb_type(dtype: str) -> str:
    upper = dtype.upper().strip()
    if upper.startswith("DECIMAL"):
        return "DECIMAL"
    aliases = {
        "INT": "INTEGER",
        "INT4": "INTEGER",
        "INT8": "BIGINT",
        "FLOAT8": "DOUBLE",
        "FLOAT4": "FLOAT",
        "BOOL": "BOOLEAN",
        "STRING": "VARCHAR",
        "TEXT": "VARCHAR",
    }
    return aliases.get(upper, upper)


def load_contract(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def evaluate_contract(
    con: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    contract: dict[str, Any],
) -> ContractReport:
    """Validate a Parquet file against a declarative YAML Model Contract."""
    table_name = contract["table"]
    checks: list[CheckResult] = []

    if not parquet_path.exists():
        checks.append(
            CheckResult(
                rule_id="file_exists",
                severity="error",
                passed=False,
                detail=f"Output file missing: {parquet_path.name}",
                violation_count=1,
            )
        )
        return ContractReport(table_name, False, 1, 0, 0, checks)

    rel_sql = f"read_parquet('{parquet_path.as_posix()}')"
    row_count = int(con.execute(f"SELECT COUNT(*) FROM {rel_sql}").fetchone()[0])

    # 1. Schema & strict data types
    desc_rows = con.execute(f"DESCRIBE SELECT * FROM {rel_sql}").fetchall()
    actual_cols = {r[0]: _normalize_duckdb_type(r[1]) for r in desc_rows}

    expected_cols = contract.get("columns", {})
    missing_cols = [c for c in expected_cols if c not in actual_cols]
    if missing_cols:
        checks.append(
            CheckResult(
                rule_id="schema_required_columns",
                severity="error",
                passed=False,
                detail=f"Missing required columns: {missing_cols}",
                violation_count=len(missing_cols),
            )
        )
    else:
        checks.append(
            CheckResult(
                rule_id="schema_required_columns",
                severity="error",
                passed=True,
                detail=f"All {len(expected_cols)} contracted columns present",
            )
        )

    for col_name, col_spec in expected_cols.items():
        if col_name not in actual_cols:
            continue
        expected_type = _normalize_duckdb_type(col_spec["type"])
        actual_type = actual_cols[col_name]
        type_ok = actual_type == expected_type or (
            expected_type == "DOUBLE" and actual_type in {"DOUBLE", "DECIMAL", "BIGINT", "INTEGER"}
        )
        if not type_ok:
            checks.append(
                CheckResult(
                    rule_id=f"type_{col_name}",
                    severity="error",
                    passed=False,
                    detail=f"Column {col_name}: expected {expected_type}, got {actual_type}",
                    violation_count=1,
                )
            )

        if col_spec.get("not_null", False) and row_count > 0:
            nulls = int(
                con.execute(
                    f'SELECT COUNT(*) FROM {rel_sql} WHERE "{col_name}" IS NULL'
                ).fetchone()[0]
            )
            checks.append(
                CheckResult(
                    rule_id=f"not_null_{col_name}",
                    severity=col_spec.get("severity", "error"),
                    passed=nulls == 0,
                    detail=f"Column {col_name} null_count={nulls}",
                    violation_count=nulls,
                )
            )

        if "accepted_values" in col_spec and row_count > 0:
            allowed = col_spec["accepted_values"]
            placeholders = ", ".join(repr(v) for v in allowed)
            bad = int(
                con.execute(
                    f'SELECT COUNT(*) FROM {rel_sql} WHERE "{col_name}" IS NOT NULL AND "{col_name}" NOT IN ({placeholders})'
                ).fetchone()[0]
            )
            checks.append(
                CheckResult(
                    rule_id=f"accepted_values_{col_name}",
                    severity=col_spec.get("severity", "error"),
                    passed=bad == 0,
                    detail=f"Column {col_name} unseen_label_rows={bad}",
                    violation_count=bad,
                )
            )

        if ("min" in col_spec or "max" in col_spec) and row_count > 0:
            conds = []
            if "min" in col_spec:
                conds.append(f'"{col_name}" < {col_spec["min"]}')
            if "max" in col_spec:
                conds.append(f'"{col_name}" > {col_spec["max"]}')
            bad = int(
                con.execute(
                    f"SELECT COUNT(*) FROM {rel_sql} WHERE {' OR '.join(conds)}"
                ).fetchone()[0]
            )
            checks.append(
                CheckResult(
                    rule_id=f"range_{col_name}",
                    severity=col_spec.get("severity", "error"),
                    passed=bad == 0,
                    detail=f"Column {col_name} out_of_range_rows={bad}",
                    violation_count=bad,
                )
            )

    # 2. Primary key uniqueness
    pk_cols = contract.get("primary_key", [])
    if pk_cols and all(c in actual_cols for c in pk_cols) and row_count > 0:
        cols_expr = ", ".join(f'"{c}"' for c in pk_cols)
        distinct_cnt = int(
            con.execute(f"SELECT COUNT(*) FROM (SELECT DISTINCT {cols_expr} FROM {rel_sql})").fetchone()[0]
        )
        dups = row_count - distinct_cnt
        checks.append(
            CheckResult(
                rule_id="primary_key_unique",
                severity="error",
                passed=dups == 0,
                detail=f"PK ({', '.join(pk_cols)}) duplicate_rows={dups}",
                violation_count=dups,
            )
        )

    # 3. Minimum row count expectation (unless allow_empty=True)
    min_rows = contract.get("min_rows", 0)
    if row_count < min_rows:
        checks.append(
            CheckResult(
                rule_id="min_rows",
                severity="error",
                passed=False,
                detail=f"row_count={row_count} < min_rows={min_rows}",
                violation_count=min_rows - row_count,
            )
        )

    # 4. Custom SQL assertions (returning failing row count)
    con.execute(f"CREATE OR REPLACE TEMP VIEW _contract_target AS SELECT * FROM {rel_sql}")
    for assertion in contract.get("assertions", []):
        rule_id = assertion["id"]
        sev = assertion.get("severity", "error")
        sql = assertion["violation_sql"]
        try:
            viol = int(con.execute(sql).fetchone()[0])
            checks.append(
                CheckResult(
                    rule_id=f"assert_{rule_id}",
                    severity=sev,
                    passed=viol == 0,
                    detail=f"{assertion.get('description', rule_id)} violations={viol}",
                    violation_count=viol,
                )
            )
        except Exception as exc:
            checks.append(
                CheckResult(
                    rule_id=f"assert_{rule_id}",
                    severity="error",
                    passed=False,
                    detail=f"Assertion SQL error: {exc}",
                    violation_count=1,
                )
            )

    errors = sum(1 for c in checks if not c.passed and c.severity == "error")
    warnings = sum(1 for c in checks if not c.passed and c.severity == "warning")
    return ContractReport(
        table_name=table_name,
        passed=errors == 0,
        error_count=errors,
        warning_count=warnings,
        row_count=row_count,
        checks=checks,
    )
