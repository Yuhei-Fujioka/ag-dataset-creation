"""Config-driven hook runner supporting both Antigravity (.agents/hooks.json) and Claude Code."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from harness.audit_logger import log_event
from harness.hooks.checks import CHECK_REGISTRY, HookDecision, HookEvent

DEFAULT_CONFIG = Path(__file__).resolve().parent / "hooks_config.yaml"


def load_hook_config(path: Path = DEFAULT_CONFIG) -> dict[str, list[str]]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def normalize_payload(raw: dict[str, Any], event_type: str) -> HookEvent:
    """Normalize Antigravity (camelCase) or Claude Code (snake_case) hook stdin payloads."""
    tool_call = raw.get("toolCall") or {}
    tool_name = (
        tool_call.get("name")
        or raw.get("tool_name")
        or raw.get("toolName")
        or ""
    )
    tool_args = (
        tool_call.get("args")
        or raw.get("tool_input")
        or raw.get("toolInput")
        or {}
    )
    cwd = raw.get("cwd") or ""
    cont_active = bool(raw.get("continuationActive") or raw.get("stop_hook_active") or False)
    return HookEvent(
        event_name=event_type,
        tool_name=str(tool_name),
        tool_args=tool_args if isinstance(tool_args, dict) else {},
        cwd=str(cwd),
        continuation_active=cont_active,
    )


def evaluate_chain(
    event: HookEvent,
    config: dict[str, list[str]] | None = None,
) -> tuple[HookDecision, str | None]:
    cfg = config if config is not None else load_hook_config()
    key_map = {
        "PreToolUse": "pre_tool_checks",
        "PostToolUse": "post_tool_checks",
        "Stop": "stop_checks",
    }
    check_names = cfg.get(key_map.get(event.event_name, ""), []) or []
    for name in check_names:
        fn = CHECK_REGISTRY.get(name)
        if fn is None:
            continue
        decision = fn(event)
        if decision.decision != "allow":
            return decision, name
    return HookDecision("allow"), None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Composable hook chain runner")
    parser.add_argument("--event", required=True, choices=["PreToolUse", "PostToolUse", "Stop"])
    parser.add_argument("--format", default="antigravity", choices=["antigravity", "claude"])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)

    raw_text = sys.stdin.read().strip()
    raw_payload = json.loads(raw_text) if raw_text else {}
    event = normalize_payload(raw_payload, args.event)
    decision, triggered_by = evaluate_chain(event, load_hook_config(args.config))

    if triggered_by is not None:
        log_event(
            f"hook_{args.event.lower()}",
            status=decision.decision,
            attributes={
                "check": triggered_by,
                "tool": event.tool_name,
                "reason": decision.reason[:240],
            },
        )

    if args.format == "antigravity":
        if args.event == "PreToolUse":
            out = {"decision": decision.decision}
            if decision.reason:
                out["reason"] = decision.reason
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.event == "Stop":
            if decision.decision == "continue":
                print(json.dumps({"decision": "continue", "reason": decision.reason}, ensure_ascii=False))
            else:
                print(json.dumps({"decision": "stop"}))
            return 0
        # PostToolUse
        if decision.decision == "deny" and decision.reason:
            print(json.dumps({"overwriteResult": f"[PostToolUse lint/dryrun warning]\n{decision.reason}"}, ensure_ascii=False))
        else:
            print("{}")
        return 0

    # Claude Code format (exit code 2 feeds stderr back to Claude to block/self-correct)
    if decision.decision in {"deny", "continue"}:
        sys.stderr.write(decision.reason + "\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
