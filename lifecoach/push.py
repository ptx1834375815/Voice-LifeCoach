from __future__ import annotations

import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import config
from .util import iso_now, log, now_local, parse_iso, read_json, write_json_atomic


MAX_PER_HOUR = 4
QUIET_START = (23, 30)
QUIET_END = (7, 0)


def is_quiet(moment: datetime | None = None) -> bool:
    moment = moment or now_local()
    minutes = moment.hour * 60 + moment.minute
    start = QUIET_START[0] * 60 + QUIET_START[1]
    end = QUIET_END[0] * 60 + QUIET_END[1]
    return minutes >= start or minutes < end


def _history_path() -> Path:
    return config.STATE_DIR / "push_history.json"


def _recent_history(moment: datetime) -> list[str]:
    history = read_json(_history_path(), [])
    if not isinstance(history, list):
        return []
    cutoff = moment - timedelta(hours=24)
    kept = []
    for item in history:
        parsed = parse_iso(item if isinstance(item, str) else None)
        if parsed is not None and parsed >= cutoff:
            kept.append(item)
    return kept


def check_window(force: bool = False) -> tuple[bool, str]:
    moment = now_local()
    if force:
        return True, "forced"
    if is_quiet(moment):
        return False, "quiet_hours"
    history = _recent_history(moment)
    cutoff = moment - timedelta(hours=1)
    recent = []
    for item in history:
        parsed = parse_iso(item)
        if parsed is not None and parsed >= cutoff:
            recent.append(item)
    if len(recent) >= MAX_PER_HOUR:
        return False, "hourly_limit"
    return True, "ok"


def push_advice(advice: str, force: bool = False, dry_run: bool = False) -> dict[str, Any]:
    allowed, reason = check_window(force=force)
    text = f"[实时建议 {now_local().strftime('%H:%M')}]\n{advice.strip()}"[:3800]
    result: dict[str, Any] = {
        "ts": iso_now(),
        "allowed": allowed,
        "reason": reason,
        "ok": False,
        "text": text,
    }
    if not allowed:
        log(f"push skipped: {reason}", "push")
        return result
    if dry_run:
        result.update(ok=True, reason="dry_run")
        return result

    hub = config.get_setting("LIFECOACH_HUB", str(Path.home() / "data/bin/hub-feishu"))
    if not hub:
        result["error"] = "hub executable missing"
        log("push failed: hub executable missing", "push")
        return result
    try:
        proc = subprocess.run(
            [hub, "--life", text],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except Exception as exc:  # noqa: BLE001 - keep supervisor alive
        result["error"] = f"{type(exc).__name__}: {exc}"
        log(f"push failed: {result['error']}", "push")
        return result

    output = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()
    result["output"] = output[-500:]
    match = re.search(r"feishu\s+(\d+)", output)
    if proc.returncode == 0 and match and match.group(1) == "0":
        result["ok"] = True
        moment = now_local()
        history = _recent_history(moment)
        history.append(iso_now())
        write_json_atomic(_history_path(), history[-200:])
        log("push ok", "push")
    else:
        result["error"] = f"hub rc={proc.returncode}: {output[-300:]}"
        log(f"push failed: {result['error']}", "push")
    return result
