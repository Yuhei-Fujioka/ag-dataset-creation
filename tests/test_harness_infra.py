"""Infrastructure verification tests for Hooks, Safe Stats, Contracts, Offloading & WAP."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import duckdb

from harness.audit_logger import offload_result
from harness.config import CONTRACTS_DIR, get_dev_data_dir
from harness.contracts import evaluate_contract, load_contract
from harness.hooks.checks import (
    HookEvent,
    block_vault,
    protect_specs_and_harness,
    require_design,
)
from harness.hooks.runner import evaluate_chain, normalize_payload
from harness.safe_stats import run_safe_stats_query


def test_hook_blocks_vault_read_and_bash() -> None:
    ev_read = HookEvent("PreToolUse", "read_file", {"Path": "/workspaces/ag-data-op/.vault/data_raw/dev/prime_contracts.parquet"}, "")
    assert block_vault(ev_read).decision == "deny"

    ev_bash = HookEvent("PreToolUse", "run_command", {"CommandLine": "ls -la .vault/oracle"}, "")
    assert block_vault(ev_bash).decision == "deny"

    ev_ok = HookEvent("PreToolUse", "read_file", {"Path": "specs/profile_dev.json"}, "")
    assert block_vault(ev_ok).decision == "allow"


def test_hook_blocks_spec_and_harness_modification() -> None:
    ev_spec = HookEvent("PreToolUse", "edit_file", {"Path": "specs/task_L1_spec.md"}, "")
    assert protect_specs_and_harness(ev_spec).decision == "deny"

    ev_harness = HookEvent("PreToolUse", "write_file", {"Path": "harness/cli.py"}, "")
    assert protect_specs_and_harness(ev_harness).decision == "deny"

    ev_ws = HookEvent("PreToolUse", "write_file", {"Path": "workspace/designs/design_l1.md"}, "")
    assert protect_specs_and_harness(ev_ws).decision == "allow"


def test_hook_enforces_design_gate() -> None:
    ev_pipe = HookEvent("PreToolUse", "write_file", {"Path": "workspace/pipelines/l1/run.py"}, "")
    # Without workspace/designs/design_l1.approved, pipeline write must be denied
    assert require_design(ev_pipe).decision == "deny"


def test_composable_hook_chain_ablation_config() -> None:
    raw = {"toolCall": {"name": "write_file", "args": {"Path": "workspace/pipelines/l1/run.py"}}}
    ev = normalize_payload(raw, "PreToolUse")

    dec_full, by_full = evaluate_chain(ev, {"pre_tool_checks": ["block_vault", "require_design"]})
    assert dec_full.decision == "deny"
    assert by_full == "require_design"

    # Ablation: removing require_design from config list allows pipeline write without changing code
    dec_ablate, by_ablate = evaluate_chain(ev, {"pre_tool_checks": ["block_vault"]})
    assert dec_ablate.decision == "allow"
    assert by_ablate is None


def test_tool_result_offloading_caps_stdout_to_30_lines() -> None:
    big_lines = [f"line {i}" for i in range(60)]
    path, out = offload_result("test_offload", {"lines": big_lines}, big_lines)
    assert path.exists()
    assert len(out.splitlines()) <= 30
    assert "[full_log]" in out
    path.unlink(missing_ok=True)


def test_safe_stats_masks_small_cells_and_forbids_unknown_table() -> None:
    dev_dir = get_dev_data_dir()
    if not (dev_dir / "prime_contracts.parquet").exists():
        return
    res = run_safe_stats_query(
        {
            "table": "prime_contracts",
            "column": "federal_action_obligation",
            "group_by": ["action_type_code"],
            "metrics": ["count", "null_rate", "quantiles"],
        },
        data_dir=dev_dir,
        min_cell_count=10,
    )
    assert res["min_cell_count"] == 10
    for row in res["rows"]:
        assert row["_cell_count"] >= 10


def test_contract_evaluator_catches_violation(tmp_path: Path) -> None:
    con = duckdb.connect(":memory:")
    bad_p = tmp_path / "bad_attrition.parquet"
    con.execute(
        f"""
        COPY (
            SELECT 'T2022Q1' AS trial_id, 1::INTEGER AS step_order, 'S1' AS criterion_name,
                   100::BIGINT AS entities_before, 30::BIGINT AS entities_excluded, 80::BIGINT AS entities_remaining
        ) TO '{bad_p.as_posix()}' (FORMAT PARQUET)
        """
    )
    contract = load_contract(CONTRACTS_DIR / "mart_tte_attrition.yaml")
    rep = evaluate_contract(con, bad_p, contract)
    con.close()
    assert not rep.passed
    assert any(c.rule_id == "assert_attrition_arithmetic" and not c.passed for c in rep.checks)


def test_profile_dev_contains_no_raw_samples() -> None:
    p = Path("specs/profile_dev.json")
    if not p.exists():
        return
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert doc["privacy_policy"]["raw_samples"] == "FORBIDDEN"
    assert doc["privacy_policy"]["min_cell_count"] >= 10
    assert date.fromisoformat(doc["generated_at"][:10])
