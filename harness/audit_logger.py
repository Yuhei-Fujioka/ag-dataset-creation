"""Structured JSONL audit logger (OTel-aligned) & lightweight Tool-Result Offloading."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness.config import LOGS_DIR, MAX_STDOUT_LINES


def _ensure_logs_dir() -> Path:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    return LOGS_DIR


def log_event(
    event_type: str,
    status: str = "ok",
    duration_ms: float | None = None,
    attributes: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """Append an OTel-compatible structured event to workspace/.harness_logs/events.jsonl."""
    logs_dir = _ensure_logs_dir()
    record: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "trace_id": trace_id or uuid.uuid4().hex[:16],
        "span_id": uuid.uuid4().hex[:8],
        "event_type": event_type,
        "status": status,
        "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
        "attributes": attributes or {},
    }
    events_path = logs_dir / "events.jsonl"
    with events_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    return record


def offload_result(
    prefix: str,
    payload: dict[str, Any],
    summary_lines: list[str],
    max_lines: int = MAX_STDOUT_LINES,
) -> tuple[Path, str]:
    """Persist full structured payload to disk and return a concise <=30-line stdout summary.

    Implements lightweight Tool-Result Offloading (inspired by AgentScope) to prevent
    long tool outputs from causing Context Rot in autonomous coding loops.
    """
    logs_dir = _ensure_logs_dir()
    ts = time.strftime("%Y%m%d_%H%M%S")
    uid = uuid.uuid4().hex[:6]
    out_path = logs_dir / f"{prefix}_{ts}_{uid}.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    lines = list(summary_lines)
    footer = f"[full_log] {out_path.relative_to(LOGS_DIR.parent.parent)}"
    if len(lines) >= max_lines:
        trimmed = lines[: max_lines - 2]
        trimmed.append(f"... ({len(lines) - (max_lines - 2)} more lines offloaded)")
        trimmed.append(footer)
        return out_path, "\n".join(trimmed)

    lines.append(footer)
    return out_path, "\n".join(lines)
