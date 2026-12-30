"""Write-Audit-Publish (WAP) blind pipeline execution runner (Netflix WAP + DQX + Chronon)."""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

import duckdb

from harness.audit_logger import log_event
from harness.config import (
    CONTRACTS_DIR,
    OUTPUTS_DIR,
    PIPELINES_DIR,
    STAGING_DIR,
    get_dev_data_dir,
)
from harness.contracts import evaluate_contract, load_contract
from harness.drift import check_relative_rate_of_change, save_metrics_snapshot
from harness.face_validity import evaluate_tte_face_validity

TASK_CONTRACT_MAP: dict[str, list[tuple[str, str]]] = {
    "L1": [
        ("stg_resolved_awards.parquet", "l1_resolved_awards.yaml"),
        ("audit_quarantine.parquet", "audit_quarantine.yaml"),
    ],
    "L2": [
        ("mart_tte_eligible.parquet", "l2_tte_eligible.yaml"),
        ("mart_tte_attrition.parquet", "mart_tte_attrition.yaml"),
    ],
    "L3": [
        ("mart_tte_cohort.parquet", "mart_tte_cohort.yaml"),
        ("mart_tte_person_period.parquet", "mart_tte_person_period.yaml"),
        ("mart_tte_attrition.parquet", "mart_tte_attrition.yaml"),
        ("audit_quarantine.parquet", "audit_quarantine.yaml"),
        ("mart_positive_control.parquet", "mart_positive_control.yaml"),
    ],
    "L4": [
        ("mart_tte_cohort.parquet", "mart_tte_cohort.yaml"),
        ("mart_tte_person_period.parquet", "mart_tte_person_period.yaml"),
        ("mart_tte_attrition.parquet", "mart_tte_attrition.yaml"),
        ("audit_quarantine.parquet", "audit_quarantine.yaml"),
    ],
}


def _load_pipeline_module(pipeline_script: Path):
    spec = importlib.util.spec_from_file_location("agent_pipeline_mod", pipeline_script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load pipeline script: {pipeline_script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "run_pipeline"):
        raise AttributeError(
            f"{pipeline_script} must expose `run_pipeline(input_dir: Path, output_dir: Path) -> dict`"
        )
    return module


def _parquet_content_hash(con: duckdb.DuckDBPyConnection, parquet_path: Path) -> str:
    """Order-independent deterministic digest of a Parquet table."""
    rel = f"read_parquet('{parquet_path.as_posix()}')"
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()]
    col_list = ", ".join(f'CAST("{c}" AS VARCHAR)' for c in cols)
    h = hashlib.sha256()
    h.update(",".join(cols).encode("utf-8"))
    rows = con.execute(
        f"SELECT md5(concat_ws('|', {col_list})) AS rh FROM {rel} ORDER BY rh"
    ).fetchall()
    for (rh,) in rows:
        h.update(str(rh).encode("utf-8"))
    return h.hexdigest()


def _check_cross_table_parity(
    con: duckdb.DuckDBPyConnection, staging_dir: Path
) -> list[dict[str, Any]]:
    """Chronon-inspired cross-table consistency & parity checks (Table 1 <-> Table 2 <-> Attrition)."""
    checks: list[dict[str, Any]] = []
    cohort_p = staging_dir / "mart_tte_cohort.parquet"
    pp_p = staging_dir / "mart_tte_person_period.parquet"
    attr_p = staging_dir / "mart_tte_attrition.parquet"

    if cohort_p.exists() and pp_p.exists():
        # 1. SUM(at_risk_days) in Table 2 == followup_days in Table 1 for every clone
        mismatch_days = int(
            con.execute(
                f"""
                WITH c AS (SELECT canonical_entity_id, time_zero, clone_arm, followup_days, outcome_flag
                           FROM read_parquet('{cohort_p.as_posix()}')),
                     p AS (SELECT canonical_entity_id, time_zero, clone_arm,
                                  SUM(at_risk_days) AS sum_days,
                                  SUM(outcome_in_period) AS sum_outcomes
                           FROM read_parquet('{pp_p.as_posix()}')
                           GROUP BY 1, 2, 3)
                SELECT COUNT(*)
                FROM c FULL OUTER JOIN p
                  USING (canonical_entity_id, time_zero, clone_arm)
                WHERE c.followup_days IS DISTINCT FROM p.sum_days
                   OR c.outcome_flag IS DISTINCT FROM p.sum_outcomes
                """
            ).fetchone()[0]
        )
        checks.append(
            {
                "id": "table1_table2_followup_outcome_parity",
                "passed": mismatch_days == 0,
                "severity": "error",
                "detail": f"Clones with Table1 vs Table2 followup_days/outcome mismatch = {mismatch_days}",
            }
        )

    if cohort_p.exists() and attr_p.exists():
        # 2. Final remaining eligible rows * 2 clones == Table 1 row count
        final_rem = con.execute(
            f"""
            SELECT SUM(entities_remaining)
            FROM (
                SELECT trial_id, entities_remaining,
                       ROW_NUMBER() OVER (PARTITION BY trial_id ORDER BY step_order DESC) AS rn
                FROM read_parquet('{attr_p.as_posix()}')
            ) WHERE rn = 1
            """
        ).fetchone()[0]
        cohort_rows = int(con.execute(f"SELECT COUNT(*) FROM read_parquet('{cohort_p.as_posix()}')").fetchone()[0])
        expected_clones = int(final_rem or 0) * 2
        checks.append(
            {
                "id": "attrition_to_cohort_clone_conservation",
                "passed": cohort_rows == expected_clones,
                "severity": "error",
                "detail": f"Attrition final_remaining*2={expected_clones} vs cohort_rows={cohort_rows}",
            }
        )

    return checks


def run_blind_wap(
    task: str,
    pipeline_script: Path | None = None,
    input_dir: Path | None = None,
    publish: bool = True,
    check_idempotency: bool = False,
) -> dict[str, Any]:
    """Execute pipeline via Write-Audit-Publish (WAP) on blind data, returning aggregate stats only."""
    t0 = time.perf_counter()
    task_key = task.upper()
    script_path = pipeline_script or (PIPELINES_DIR / task_key.lower() / "run.py")
    data_dir = input_dir or get_dev_data_dir()

    if not script_path.exists():
        return {
            "task": task_key,
            "published": False,
            "passed": False,
            "error": f"Pipeline entrypoint not found: {script_path}",
        }
    if not data_dir.exists():
        return {
            "task": task_key,
            "published": False,
            "passed": False,
            "error": f"Input data directory not found in Vault: {data_dir.name}",
        }

    run_id = f"{task_key.lower()}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    staging_path = STAGING_DIR / run_id
    staging_path.mkdir(parents=True, exist_ok=True)

    # --- WRITE PHASE (isolated staging) ---
    try:
        module = _load_pipeline_module(script_path)
        stage_meta = module.run_pipeline(data_dir, staging_path) or {}
    except Exception as exc:
        shutil.rmtree(staging_path, ignore_errors=True)
        dur = (time.perf_counter() - t0) * 1000
        log_event("wap_run_blind", status="error", duration_ms=dur, attributes={"task": task_key, "error": str(exc)})
        return {
            "task": task_key,
            "run_id": run_id,
            "published": False,
            "passed": False,
            "error": f"{type(exc).__name__}: {exc}",
        }

    # --- AUDIT PHASE ---
    con = duckdb.connect(":memory:")
    contract_reports: list[dict[str, Any]] = []
    drift_alerts: list[dict[str, Any]] = []
    total_errors = 0
    total_warnings = 0

    for filename, contract_file in TASK_CONTRACT_MAP.get(task_key, []):
        cpath = CONTRACTS_DIR / contract_file
        if not cpath.exists():
            continue
        contract = load_contract(cpath)
        report = evaluate_contract(con, staging_path / filename, contract)
        contract_reports.append(report.to_dict())
        total_errors += report.error_count
        total_warnings += report.warning_count

        # Metrics Repository anomaly check (Deequ RelativeRateOfChange)
        scalar_metrics = {"row_count": float(report.row_count)}
        alerts = check_relative_rate_of_change(task_key, contract["table"], scalar_metrics)
        if alerts:
            drift_alerts.extend({"table": contract["table"], **a} for a in alerts)
            total_warnings += len(alerts)

    # Cross-table parity (Chronon)
    parity_checks = _check_cross_table_parity(con, staging_path)
    total_errors += sum(1 for c in parity_checks if not c["passed"] and c.get("severity") == "error")

    # Face Validity Gate (Survival Analysis + Positive Control) for L3/L4
    face_validity: dict[str, Any] | None = None
    if task_key in {"L3", "L4"} and (staging_path / "mart_tte_cohort.parquet").exists():
        pc_path = staging_path / "mart_positive_control.parquet"
        face_validity = evaluate_tte_face_validity(
            con,
            staging_path / "mart_tte_cohort.parquet",
            pc_path if pc_path.exists() else None,
        )
        if not face_validity["passed"]:
            total_errors += sum(
                1 for c in face_validity["checks"] if not c["passed"] and c.get("severity") == "error"
            )

    # Optional Idempotency Replay check (Astronomer de-bench)
    idempotency_ok: bool | None = None
    if check_idempotency and total_errors == 0:
        replay_dir = STAGING_DIR / f"{run_id}_replay"
        replay_dir.mkdir(parents=True, exist_ok=True)
        try:
            module.run_pipeline(data_dir, replay_dir)
            idempotency_ok = True
            for filename, _ in TASK_CONTRACT_MAP.get(task_key, []):
                p1 = staging_path / filename
                p2 = replay_dir / filename
                if p1.exists() and p2.exists():
                    if _parquet_content_hash(con, p1) != _parquet_content_hash(con, p2):
                        idempotency_ok = False
                        total_errors += 1
        finally:
            shutil.rmtree(replay_dir, ignore_errors=True)

    passed = total_errors == 0

    # --- PUBLISH PHASE (atomic promotion only if all error-level audits pass) ---
    published = False
    if passed and publish:
        dest = OUTPUTS_DIR / task_key.lower()
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staging_path), str(dest))
        published = True
        for cr in contract_reports:
            save_metrics_snapshot(task_key, cr["table_name"], {"row_count": float(cr["row_count"])})
    else:
        shutil.rmtree(staging_path, ignore_errors=True)

    con.close()
    dur = (time.perf_counter() - t0) * 1000
    result = {
        "task": task_key,
        "run_id": run_id,
        "passed": passed,
        "published": published,
        "duration_ms": round(dur, 2),
        "error_count": total_errors,
        "warning_count": total_warnings,
        "stage_checkpoints": stage_meta,
        "contracts": contract_reports,
        "parity_checks": parity_checks,
        "face_validity": face_validity,
        "drift_alerts": drift_alerts,
        "idempotency_replay_passed": idempotency_ok,
    }
    log_event(
        "wap_run_blind",
        status="ok" if passed else "failed",
        duration_ms=dur,
        attributes={
            "task": task_key,
            "published": published,
            "error_count": total_errors,
            "warning_count": total_warnings,
        },
    )
    return result
