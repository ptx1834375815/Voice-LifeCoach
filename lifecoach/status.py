from __future__ import annotations

import argparse
import json
import os
import subprocess

from . import config
from .upload_server import detect_bind_host
from .util import now_local, parse_iso, read_json, read_jsonl


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _tmux_state() -> str:
    try:
        proc = subprocess.run(
            ["tmux", "has-session", "-t", "lifecoach_run"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception as exc:  # noqa: BLE001
        return f"unknown ({type(exc).__name__})"
    return "running" if proc.returncode == 0 else "not_running"


def collect() -> dict:
    config.ensure_dirs()
    heartbeat = read_json(config.STATE_DIR / "heartbeat.json", {})
    pid_info = read_json(config.STATE_DIR / "supervisor.pid", {})
    pid = int(pid_info.get("pid", 0) or 0)
    hb_time = parse_iso(heartbeat.get("ts"))
    age = None if hb_time is None else round((now_local() - hb_time).total_seconds(), 1)
    today = now_local().strftime("%Y-%m-%d")
    transcript = read_jsonl(config.TRANSCRIPT_DIR / f"{today}.jsonl")
    suggestions = [
        row
        for row in read_jsonl(config.DATA_DIR / "suggestions.jsonl")
        if row.get("ts", "")[:10] == today
    ]
    usage = [
        row
        for row in read_jsonl(config.DATA_DIR / "usage.jsonl")
        if row.get("ts", "")[:10] == today
    ]
    last_advice = suggestions[-1] if suggestions else None
    host = detect_bind_host()
    port = config.int_setting("LIFECOACH_UPLOAD_PORT", 8787)
    return {
        "now": now_local().isoformat(timespec="seconds"),
        "tmux_session": _tmux_state(),
        "upload_endpoint": f"http://{host}:{port}/upload",
        "supervisor": {
            "pid": pid,
            "alive": _alive(pid) if pid else False,
            "status": pid_info.get("status"),
            "heartbeat_age_seconds": age,
        },
        "components": read_json(config.STATE_DIR / "components.json", {}),
        "today": {
            "transcript_lines": len(transcript),
            "transcript_chars": sum(len(row.get("text", "")) for row in transcript),
            "advice_count": len(suggestions),
            "usage_total_tokens": sum(int(row.get("total_tokens", 0) or 0) for row in usage),
        },
        "last_advice": (
            {
                "ts": last_advice.get("ts"),
                "trigger": last_advice.get("trigger"),
                "advice": last_advice.get("advice"),
            }
            if last_advice
            else None
        ),
        "pending_pushes": len(read_json(config.STATE_DIR / "pending_advice.json", [])),
        "feishu_poll": read_json(config.STATE_DIR / "feishu_poll.json", {}),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show lifecoach runtime status")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    state = collect()
    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        sup = state["supervisor"]
        print(
            f"tmux: {state['tmux_session']}  supervisor: pid={sup['pid']} alive={sup['alive']} status={sup['status']}"
        )
        heartbeat = sup["heartbeat_age_seconds"]
        print(f"heartbeat: {'n/a' if heartbeat is None else str(heartbeat) + 's ago'}")
        print(f"upload: {state['upload_endpoint']}")
        for name, info in state["components"].items():
            print(f"component {name}: {info.get('status')} {info.get('detail', '')}")
        today = state["today"]
        feishu = state.get("feishu_poll") or {}
        if feishu:
            print(
                f"feishu poll: last_create_time={feishu.get('last_create_time')} updated={feishu.get('updated_at')}"
            )
        print(
            f"today: transcript={today['transcript_lines']} lines/{today['transcript_chars']} chars, "
            f"advice={today['advice_count']}, tokens={today['usage_total_tokens']}, pending={state['pending_pushes']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
