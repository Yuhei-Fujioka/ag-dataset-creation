"""Unified CLI entrypoint for the Blind-Data Data Engineering Harness."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import duckdb

from harness.audit_logger import log_event, offload_result
from harness.blind_runner import run_blind_wap
from harness.config import LOGS_DIR, REPO_ROOT, SPECS_DIR, get_hidden_eval_dir
from harness.safe_stats import run_safe_stats_query


def _cmd_profile(args: argparse.Namespace) -> int:
    profile_path = SPECS_DIR / "profile_dev.json"
    if not profile_path.exists():
        print(f"Profile not found: {profile_path}", file=sys.stderr)
        return 1
    data = json.loads(profile_path.read_text(encoding="utf-8"))
    if args.table:
        tbl = data.get("tables", {}).get(args.table)
        if tbl is None:
            print(f"Unknown table '{args.table}'. Available: {list(data.get('tables', {}))}", file=sys.stderr)
            return 1
        print(json.dumps({args.table: tbl}, indent=2, ensure_ascii=False))
    else:
        summary = {
            "dataset_version": data.get("dataset_version"),
            "privacy_policy": data.get("privacy_policy"),
            "tables": {
                k: {"row_count": v.get("row_count"), "columns": list(v.get("columns", {}).keys())}
                for k, v in data.get("tables", {}).items()
            },
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    res = run_safe_stats_query(spec)
    lines = [
        f"Safe Stats Query: table={res['table']} col={res['column']} group_by={res['group_by']}",
        f"min_cell_count={res['min_cell_count']} suppressed_cells={res['suppressed_small_cells']} returned_rows={len(res['rows'])}",
    ]
    for row in res["rows"][:20]:
        lines.append("  " + json.dumps(row, ensure_ascii=False, default=str))
    _, out = offload_result("safe_stats", res, lines)
    log_event("safe_stats_query", status="ok", attributes={"table": res["table"], "rows": len(res["rows"])})
    print(out)
    return 0


def _cmd_run_blind(args: argparse.Namespace) -> int:
    res = run_blind_wap(
        task=args.task,
        pipeline_script=args.pipeline,
        publish=not args.no_publish,
        check_idempotency=args.check_idempotency,
    )
    lines = [
        f"WAP Blind Run: task={res.get('task')} passed={res.get('passed')} published={res.get('published')} "
        f"errors={res.get('error_count', 1)} warnings={res.get('warning_count', 0)} ({res.get('duration_ms', 0)}ms)",
    ]
    if "error" in res:
        lines.append(f"  ERROR: {res['error']}")
    for cr in res.get("contracts", []):
        status = "PASS" if cr["passed"] else "FAIL"
        lines.append(
            f"  [Contract] {cr['table_name']}: {status} rows={cr['row_count']} err={cr['error_count']} warn={cr['warning_count']}"
        )
        for chk in cr["checks"]:
            if not chk["passed"]:
                lines.append(f"    - ({chk['severity']}) {chk['rule_id']}: {chk['detail']}")
    for pc in res.get("parity_checks", []):
        if not pc["passed"]:
            lines.append(f"  [Parity FAIL] {pc['id']}: {pc['detail']}")
    fv = res.get("face_validity")
    if fv:
        lines.append(f"  [Face Validity] passed={fv['passed']}")
        for chk in fv["checks"]:
            mark = "PASS" if chk["passed"] else "FAIL"
            lines.append(f"    - [{mark}] {chk['id']}: {chk['detail']}")
    if res.get("idempotency_replay_passed") is not None:
        lines.append(f"  [Idempotency Replay] passed={res['idempotency_replay_passed']}")
    for da in res.get("drift_alerts", []):
        lines.append(
            f"  [Drift WARN] {da['table']}.{da['metric']} rel_change={da['relative_change']} (prev={da['previous']} cur={da['current']})"
        )

    _, out = offload_result(f"blind_{args.task.lower()}", res, lines)
    print(out)
    return 0 if res.get("passed") else 1


def _cmd_test_track_b(args: argparse.Namespace) -> int:
    cmd = ["pytest", "workspace/tests", "-q", "--tb=short"]
    if args.task:
        cmd.extend(["-k", args.task.lower()])
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    lines = [f"Track B pytest exit_code={proc.returncode}"] + combined.splitlines()
    _, out = offload_result("track_b", {"returncode": proc.returncode, "output": combined}, lines)
    log_event("test_track_b", status="ok" if proc.returncode == 0 else "failed", attributes={"task": args.task})
    print(out)
    return proc.returncode


def _cmd_eval_hidden(args: argparse.Namespace) -> int:
    eval_script = get_hidden_eval_dir() / "evaluate.py"
    if not eval_script.exists():
        print(f"Hidden evaluator not found in Vault: {eval_script}", file=sys.stderr)
        return 1
    cmd = [sys.executable, str(eval_script), "--task", args.task]
    if args.pipeline:
        cmd.extend(["--pipeline", str(args.pipeline)])
    if args.prove:
        cmd.append("--prove")
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False)
    return proc.returncode


def _cmd_audit_summary(_args: argparse.Namespace) -> int:
    events_path = LOGS_DIR / "events.jsonl"
    if not events_path.exists():
        print("No audit events logged yet.")
        return 0
    con = duckdb.connect(":memory:")
    rows = con.execute(
        f"""
        SELECT event_type, status, COUNT(*) AS cnt, ROUND(AVG(duration_ms), 1) AS avg_ms
        FROM read_json_auto('{events_path.as_posix()}')
        GROUP BY 1, 2
        ORDER BY cnt DESC, event_type
        """
    ).fetchall()
    con.close()
    print(f"{'event_type':<24} {'status':<10} {'count':>6} {'avg_ms':>10}")
    print("-" * 54)
    for et, st, cnt, avg_ms in rows:
        print(f"{str(et):<24} {str(st):<10} {int(cnt):>6} {str(avg_ms or '-'):>10}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness", description="Blind-data Agent DE Harness CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_prof = sub.add_parser("profile", help="Inspect pre-computed Dev data profile (zero raw rows)")
    p_prof.add_argument("--table", help="Specific table name")
    p_prof.set_defaults(func=_cmd_profile)

    p_stats = sub.add_parser("stats", help="Run k-anonymity masked aggregate query")
    p_stats.add_argument("--spec", required=True, help="Path to JSON stats query spec")
    p_stats.set_defaults(func=_cmd_stats)

    p_blind = sub.add_parser("run-blind", help="Run pipeline via WAP on Dev Vault data")
    p_blind.add_argument("--task", required=True, choices=["L1", "L2", "L3", "L4"])
    p_blind.add_argument("--pipeline", type=Path, help="Optional explicit path to run.py")
    p_blind.add_argument("--no-publish", action="store_true", help="Run audit only without publishing")
    p_blind.add_argument("--check-idempotency", action="store_true", help="Run twice and assert deterministic parity")
    p_blind.set_defaults(func=_cmd_run_blind)

    p_tb = sub.add_parser("test-track-b", help="Run Track B synthetic boundary, invariant, and metamorphic tests")
    p_tb.add_argument("--task", choices=["L1", "L2", "L3", "L4"], help="Filter by task")
    p_tb.set_defaults(func=_cmd_test_track_b)

    p_eval = sub.add_parser("eval-hidden", help="[Human/Evaluator] Run Track A Hidden Oracle evaluation")
    p_eval.add_argument("--task", required=True, choices=["L1", "L2", "L3", "L4"])
    p_eval.add_argument("--pipeline", type=Path, help="Optional pipeline path")
    p_eval.add_argument("--prove", action="store_true", help="Run Bidirectional Proofing (Oracle Pass / Buggy Fail)")
    p_eval.set_defaults(func=_cmd_eval_hidden)

    p_aud = sub.add_parser("audit-summary", help="Aggregate structured JSONL audit events via DuckDB")
    p_aud.set_defaults(func=_cmd_audit_summary)

    parsed = parser.parse_args(argv)
    return int(parsed.func(parsed))


if __name__ == "__main__":
    raise SystemExit(main())
