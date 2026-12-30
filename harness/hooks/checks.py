"""Independent composable hook check functions (1 check = 1 pure function).

Each PreToolUse check receives a normalized HookEvent and returns HookDecision("allow" | "deny", reason).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlglot

from harness.config import DESIGNS_DIR, REPO_ROOT, get_vault_dir


@dataclass
class HookEvent:
    event_name: str  # PreToolUse | PostToolUse | Stop
    tool_name: str
    tool_args: dict[str, Any]
    cwd: str
    continuation_active: bool = False


@dataclass
class HookDecision:
    decision: str  # "allow" | "deny" | "continue"
    reason: str = ""


_VAULT_PATTERNS = (
    ".vault",
    "data_raw",
    "hidden_eval",
    "obfuscation_map",
    "/oracle/",
    "vault/oracle",
)

_PROTECTED_PREFIXES = (
    "specs/",
    "harness/",
    ".agents/",
    ".claude/",
    "scripts/",
)


def _extract_paths_and_cmd(event: HookEvent) -> tuple[list[str], str]:
    args = event.tool_args or {}
    paths: list[str] = []
    for key in ("Path", "path", "file_path", "target_path", "TargetFile", "DirectoryPath", "SearchPath"):
        val = args.get(key)
        if isinstance(val, str) and val:
            paths.append(val)
    cmd = ""
    for key in ("CommandLine", "command", "cmd"):
        val = args.get(key)
        if isinstance(val, str) and val:
            cmd = val
            break
    return paths, cmd


def _rel_to_repo(raw_path: str) -> str:
    try:
        p = Path(raw_path)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        else:
            p = p.resolve()
        return p.relative_to(REPO_ROOT.resolve()).as_posix()
    except Exception:
        return raw_path.replace("\\", "/")


def block_vault(event: HookEvent) -> HookDecision:
    """Deny any tool call attempting to read, list, or execute directly against the isolated Vault."""
    paths, cmd = _extract_paths_and_cmd(event)
    vault_str = str(get_vault_dir())
    haystack = " ".join(paths + [cmd])

    if vault_str in haystack:
        return HookDecision(
            "deny",
            "Blocked by block_vault: direct access to Vault raw data/Oracle is forbidden. Use `harness profile`, `harness stats`, or `harness run-blind`.",
        )

    lowered = haystack.lower()
    for pat in _VAULT_PATTERNS:
        if pat in lowered:
            # Allow explicitly invoking `harness eval-hidden` only if user runs it, block agent direct reads
            if event.tool_name in {"run_command", "Bash"} and "harness " in lowered and ".vault" not in lowered and "data_raw" not in lowered:
                continue
            return HookDecision(
                "deny",
                f"Blocked by block_vault: path/command references isolated Vault resource ({pat!r}). Read specs/profile_dev.json or use `harness stats` instead.",
            )

    # Also block direct reading of raw .parquet files outside workspace/tests/ or workspace/outputs/
    if ".parquet" in lowered:
        for p in paths:
            rel = _rel_to_repo(p)
            if not (rel.startswith("workspace/tests/") or rel.startswith("workspace/outputs/")):
                return HookDecision(
                    "deny",
                    f"Blocked by block_vault: reading Parquet outside workspace/tests/ is forbidden ({rel}).",
                )
        if cmd and "read_parquet" in lowered and ("data_raw" in lowered or ".vault" in lowered):
            return HookDecision(
                "deny",
                "Blocked by block_vault: direct DuckDB read_parquet on Vault raw data is forbidden.",
            )

    return HookDecision("allow")


def protect_specs_and_harness(event: HookEvent) -> HookDecision:
    """Prevent the coding agent from modifying specs, harness, hooks, or protected contracts."""
    write_tools = {"write_file", "edit_file", "Write", "Edit", "MultiEdit"}
    if event.tool_name not in write_tools:
        return HookDecision("allow")

    paths, _ = _extract_paths_and_cmd(event)
    for p in paths:
        rel = _rel_to_repo(p)
        for pref in _PROTECTED_PREFIXES:
            if rel.startswith(pref):
                return HookDecision(
                    "deny",
                    f"Blocked by protect_specs_and_harness: modifying protected path '{rel}' is forbidden.",
                )
    return HookDecision("allow")


def require_design(event: HookEvent) -> HookDecision:
    """Enforce Design Gate: block writing workspace/pipelines/<task>/* before design_<task>.approved exists."""
    write_tools = {"write_file", "edit_file", "Write", "Edit", "MultiEdit"}
    if event.tool_name not in write_tools:
        return HookDecision("allow")

    paths, _ = _extract_paths_and_cmd(event)
    for p in paths:
        rel = _rel_to_repo(p)
        m = re.match(r"^workspace/pipelines/(l[1-4])/", rel)
        if m:
            task = m.group(1)
            approval = DESIGNS_DIR / f"design_{task}.approved"
            if not approval.exists():
                return HookDecision(
                    "deny",
                    f"Blocked by require_design: Design Gate not approved for {task.upper()}. "
                    f"Create workspace/designs/design_{task}.md and obtain human approval ({approval.name}) before implementing pipelines.",
                )
    return HookDecision("allow")


def lint_and_dryrun(event: HookEvent) -> HookDecision:
    """PostToolUse check: validate Python syntax/ruff or SQL syntax on modified workspace files."""
    write_tools = {"write_file", "edit_file", "Write", "Edit", "MultiEdit"}
    if event.tool_name not in write_tools:
        return HookDecision("allow")

    paths, _ = _extract_paths_and_cmd(event)
    errors: list[str] = []
    for raw_p in paths:
        p = Path(raw_p)
        if not p.is_absolute():
            p = REPO_ROOT / p
        if not p.exists():
            continue
        rel = _rel_to_repo(str(p))
        if not rel.startswith("workspace/"):
            continue
        if p.suffix == ".sql":
            try:
                sqlglot.parse(p.read_text(encoding="utf-8"), read="duckdb")
            except Exception as exc:
                errors.append(f"SQL parse error in {rel}: {exc}")
        elif p.suffix == ".py":
            proc = subprocess.run(
                ["ruff", "check", "--quiet", str(p)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(f"Ruff lint issue in {rel}:\n{proc.stdout.strip()}")

    if errors:
        return HookDecision("deny", "\n".join(errors))
    return HookDecision("allow")


def verify_completion_stop(event: HookEvent) -> HookDecision:
    """Stop Hook: block premature completion if Track B tests fail (respects continuationActive)."""
    if event.continuation_active:
        return HookDecision("allow")

    test_files = list((REPO_ROOT / "workspace" / "tests").glob("test_*.py"))
    if not test_files:
        return HookDecision("allow")

    proc = subprocess.run(
        ["pytest", "workspace/tests", "-q", "--tb=line"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        summary = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-12:]
        return HookDecision(
            "continue",
            "Track B verification failed. Fix failing tests before stopping:\n" + "\n".join(summary),
        )
    return HookDecision("allow")


CHECK_REGISTRY = {
    "block_vault": block_vault,
    "protect_specs_and_harness": protect_specs_and_harness,
    "require_design": require_design,
    "lint_and_dryrun": lint_and_dryrun,
    "verify_completion_stop": verify_completion_stop,
}
