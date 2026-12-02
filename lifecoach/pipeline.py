from __future__ import annotations

import argparse
import json
import os
import shutil
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import config
from .advisor import generate_advice
from .push import check_window, push_advice
from .transcribe import content_char_count, filter_repetition, transcribe_file
from .util import (
    append_jsonl,
    iso_now,
    log,
    now_local,
    parse_iso,
    read_json,
    read_jsonl,
    write_json_atomic,
)


WAKE_WORDS = ("安排一下", "下一步", "提醒我", "记一下")
SUGGESTIONS_PATH = config.DATA_DIR / "suggestions.jsonl"
PENDING_PATH = config.STATE_DIR / "pending_advice.json"
COACH_STATE_PATH = config.STATE_DIR / "coach_state.json"
PROCESSED_PATH = config.STATE_DIR / "processed.json"
HEARTBEAT_PATH = config.STATE_DIR / "heartbeat.json"
# 连续多次转写失败的文件（典型：手机被冻结写出的缺 moov 空壳 m4a）移入 bad/ 隔离，
# 不再无限重试；bad/ 中的文件保留原件供查证，不删除。
MAX_TRANSCRIBE_ATTEMPTS = 5
BAD_DIR = config.INBOX_DIR / "bad"


def _transcript_path(moment=None) -> Path:
    return config.TRANSCRIPT_DIR / f"{(moment or now_local()).strftime('%Y-%m-%d')}.jsonl"


def _recent_transcript(minutes: int = 30) -> list[dict[str, Any]]:
    now = now_local()
    cutoff = now - timedelta(minutes=minutes)
    rows: list[dict[str, Any]] = []
    for offset in (0, 1):
        day = now - timedelta(days=offset)
        rows.extend(read_jsonl(config.TRANSCRIPT_DIR / f"{day:%Y-%m-%d}.jsonl"))
    result = []
    for row in rows:
        parsed = parse_iso(row.get("ts"))
        if parsed is not None and parsed >= cutoff and row.get("text"):
            result.append(row)
    result.sort(key=lambda item: item.get("ts", ""))
    return result


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    return f"{path.name}:{stat.st_size}:{stat.st_mtime_ns}"


def _processed_state() -> dict[str, Any]:
    state = read_json(PROCESSED_PATH, {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("files", {})
    state.setdefault("failures", {})
    return state


def _coach_state() -> dict[str, Any]:
    state = read_json(COACH_STATE_PATH, {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("watermark_ts", None)
    state.setdefault("watermark_key", None)
    state.setdefault("last_advice_at", None)
    state.setdefault("advice_count", 0)
    return state


def ready_files(once: bool = False) -> list[Path]:
    config.ensure_dirs()
    now = time.time()
    stable_after = config.float_setting("LIFECOACH_STABLE_SECONDS", 1.0)
    files: list[Path] = []
    for path in config.INBOX_DIR.iterdir():
        if not path.is_file() or path.suffix.lower() not in config.AUDIO_EXTS:
            continue
        if path.name.startswith(".") or ".part-" in path.name or path.name.endswith(".tmp.wav"):
            continue
        try:
            if now - path.stat().st_mtime < stable_after:
                continue
        except OSError:
            continue
        files.append(path)
    return sorted(files, key=lambda item: item.stat().st_mtime)


def _move_processed(path: Path) -> Path:
    dest_dir = config.INBOX_DIR / "processed" / now_local().strftime("%Y-%m-%d")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    if dest.exists():
        dest = dest_dir / f"{path.stem}.{now_local():%H%M%S}.{uuid.uuid4().hex[:6]}{path.suffix}"
    shutil.move(str(path), str(dest))
    return dest


def process_file(path: Path) -> dict[str, Any]:
    started = time.time()
    file_mtime = path.stat().st_mtime
    log(f"transcribing {path.name} ({path.stat().st_size} bytes)", "pipeline")
    result = transcribe_file(path)
    latency = time.time() - file_mtime
    record = {
        "ts": iso_now(),
        "source": path.name,
        "text": result["text"],
        "raw_text": result.get("raw_text", result["text"]),
        "raw_chars": result.get("raw_chars", len(result["text"])),
        "content_chars": result.get("content_chars", len(result["text"])),
        "repeat_filter": result.get("repeat_filter"),
        "audio_seconds": result["audio_seconds"],
        "latency_seconds": round(latency, 3),
        "transcribe_seconds": result["transcribe_seconds"],
        "model_load_seconds": result["model_load_seconds"],
        "model": result["model"],
        "language": result["language"],
        "language_probability": result["language_probability"],
        "chars": len(result["text"]),
    }
    append_jsonl(_transcript_path(), record)
    log(
        f"transcribed {path.name}: {record['chars']} chars, "
        f"audio={record['audio_seconds']}s, transcribe={record['transcribe_seconds']}s, "
        f"latency={record['latency_seconds']}s",
        "pipeline",
    )
    repeat = record.get("repeat_filter") or {}
    if repeat.get("removed_chars"):
        log(
            f"repetition filter {path.name}: removed {repeat['removed_chars']} chars "
            f"(raw={repeat.get('raw_chars')}, kept={repeat.get('filtered_chars')})",
            "pipeline",
        )
    record["_elapsed"] = round(time.time() - started, 3)
    return record


def _mark_processed(path: Path, fingerprint: str) -> None:
    state = _processed_state()
    state["files"][fingerprint] = {
        "name": path.name,
        "ts": iso_now(),
    }
    if len(state["files"]) > 5000:
        state["files"] = dict(list(state["files"].items())[-4000:])
    write_json_atomic(PROCESSED_PATH, state)


def scan_and_transcribe(once: bool = False) -> list[dict[str, Any]]:
    state = _processed_state()
    records: list[dict[str, Any]] = []
    for path in ready_files(once=once):
        try:
            fingerprint = _fingerprint(path)
        except OSError:
            continue
        if fingerprint in state["files"]:
            _move_processed(path)
            continue
        failure = state["failures"].get(fingerprint)
        if failure and time.time() < float(failure.get("next_retry", 0)):
            continue
        try:
            record = process_file(path)
            _mark_processed(path, fingerprint)
            moved = _move_processed(path)
            record["moved_to"] = str(moved)
            records.append(record)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the loop
            attempts = int((failure or {}).get("attempts", 0)) + 1
            state = _processed_state()
            if attempts >= MAX_TRANSCRIBE_ATTEMPTS:
                try:
                    BAD_DIR.mkdir(parents=True, exist_ok=True)
                    dest = BAD_DIR / path.name
                    if dest.exists():
                        dest = BAD_DIR / f"{path.stem}.{uuid.uuid4().hex[:6]}{path.suffix}"
                    shutil.move(str(path), str(dest))
                    state["failures"].pop(fingerprint, None)
                    write_json_atomic(PROCESSED_PATH, state)
                    log(
                        f"quarantined {path.name} after {attempts} failed attempts -> bad/{dest.name}",
                        "pipeline",
                    )
                    continue
                except OSError:
                    log(f"quarantine failed for {path.name}", "pipeline")
            state["failures"][fingerprint] = {
                "name": path.name,
                "attempts": attempts,
                "error": f"{type(exc).__name__}: {exc}"[:500],
                "next_retry": time.time() + min(600, 15 * (2 ** min(attempts, 5))),
                "ts": iso_now(),
            }
            write_json_atomic(PROCESSED_PATH, state)
            log(
                f"transcribe failed {path.name}: {type(exc).__name__}: {exc}",
                "pipeline",
            )
    return records


def _row_key(row: dict[str, Any]) -> str:
    return f"{row.get('ts', '')}|{row.get('source', '')}|{row.get('chars', '')}"


def _new_rows_since_watermark(
    rows: list[dict[str, Any]], watermark: str | None, watermark_key: str | None
) -> list[dict[str, Any]]:
    if watermark_key:
        for index in range(len(rows) - 1, -1, -1):
            if _row_key(rows[index]) == watermark_key:
                return rows[index + 1 :]
    if not watermark:
        return rows
    cutoff = parse_iso(watermark)
    if cutoff is None:
        return rows
    return [row for row in rows if (parse_iso(row.get("ts")) or cutoff) > cutoff]


def check_trigger(force: bool = False) -> dict[str, Any]:
    state = _coach_state()
    rows = _recent_transcript(30)
    usable_rows: list[dict[str, Any]] = []
    for row in rows:
        cleaned, _ = filter_repetition(str(row.get("text", "")))
        content_chars = content_char_count(cleaned)
        if content_chars < 3:
            continue
        enriched = dict(row)
        enriched["text"] = cleaned
        enriched["content_chars"] = content_chars
        usable_rows.append(enriched)
    new_rows = _new_rows_since_watermark(
        usable_rows, state.get("watermark_ts"), state.get("watermark_key")
    )
    new_text = "".join(row.get("text", "") for row in new_rows)
    new_chars = sum(int(row.get("content_chars", 0)) for row in new_rows)
    wake = [word for word in WAKE_WORDS if word in new_text]
    last = parse_iso(state.get("last_advice_at"))
    elapsed_minutes = None if last is None else (now_local() - last).total_seconds() / 60
    threshold_chars = config.int_setting("LIFECOACH_ADVICE_CHARS", 200)
    threshold_minutes = config.float_setting("LIFECOACH_ADVICE_MINUTES", 10.0)

    reasons: list[str] = []
    if wake:
        reasons.append("wake_word:" + ",".join(wake))
    if new_chars >= threshold_chars:
        if elapsed_minutes is None or elapsed_minutes >= threshold_minutes:
            reasons.append(f"chars:{new_chars}")
    if force and new_rows:
        reasons.append("forced")
    return {
        "trigger": bool(reasons),
        "reasons": reasons,
        "new_chars": new_chars,
        "new_text": new_text,
        "rows": new_rows,
        "elapsed_minutes": None if elapsed_minutes is None else round(elapsed_minutes, 2),
    }


def _pending() -> list[dict[str, Any]]:
    value = read_json(PENDING_PATH, [])
    return value if isinstance(value, list) else []


def _save_pending(items: list[dict[str, Any]]) -> None:
    write_json_atomic(PENDING_PATH, items[-20:])


def flush_pending(force_push: bool = False, dry_run_push: bool = False) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    items = _pending()
    if not items:
        return results
    remaining: list[dict[str, Any]] = []
    for item in items:
        if float(item.get("next_attempt", 0) or 0) > time.time() and not force_push:
            remaining.append(item)
            continue
        created = parse_iso(item.get("ts"))
        age_minutes = None if created is None else (now_local() - created).total_seconds() / 60
        if age_minutes is not None and age_minutes > 30 and not force_push:
            append_jsonl(config.STATE_DIR / "expired_advice.jsonl", item)
            log("pending advice expired before delivery", "pipeline")
            continue
        result = push_advice(item.get("text", ""), force=force_push, dry_run=dry_run_push)
        result["id"] = item.get("id")
        results.append(result)
        if not result.get("ok"):
            item["next_attempt"] = time.time() + 60
            remaining.append(item)
        else:
            append_jsonl(
                config.STATE_DIR / "deliveries.jsonl",
                {"ts": iso_now(), "id": item.get("id"), "ok": True},
            )
    _save_pending(remaining)
    return results


def maybe_advise(
    force: bool = False,
    force_push: bool = False,
    dry_run_push: bool = False,
) -> dict[str, Any]:
    trigger = check_trigger(force=force)
    outcome: dict[str, Any] = {"trigger": trigger, "generated": None, "push": []}
    if not trigger["trigger"]:
        return outcome
    if not force_push and not force:
        _allowed, reason = check_window(force=False)
        if reason in {"quiet_hours", "hourly_limit"}:
            outcome["skipped"] = reason
            log(f"advice skipped: {reason}", "pipeline")
            return outcome

    profile = ""
    try:
        profile = config.PROFILE_PATH.read_text(encoding="utf-8")
    except OSError:
        profile = "（profile.md 未找到）"
    sent_today: list[str] = []
    delivered_ids = {
        row.get("id") for row in read_jsonl(config.STATE_DIR / "deliveries.jsonl") if row.get("ok")
    }
    for row in read_jsonl(SUGGESTIONS_PATH):
        if (
            row.get("ts", "")[:10] == now_local().strftime("%Y-%m-%d")
            and row.get("id") in delivered_ids
            and row.get("advice")
        ):
            sent_today.append(row["advice"])
    recent_text = "\n".join(row.get("text", "") for row in trigger["rows"])
    advice = generate_advice(
        recent_text,
        profile,
        sent_today,
        ";".join(trigger["reasons"]),
    )
    outcome["generated"] = advice
    if not advice.get("ok"):
        log(f"advice failed: {advice.get('error')}", "pipeline")
        return outcome

    state = _coach_state()
    pending_id = uuid.uuid4().hex[:12]
    last_row = trigger["rows"][-1] if trigger["rows"] else {}
    state["watermark_ts"] = last_row.get("ts") or iso_now()
    state["watermark_key"] = _row_key(last_row) if last_row else None
    state["last_advice_at"] = iso_now()
    state["advice_count"] = int(state.get("advice_count", 0)) + 1
    write_json_atomic(COACH_STATE_PATH, state)

    suggestion = {
        "id": pending_id,
        "ts": iso_now(),
        "trigger": ";".join(trigger["reasons"]),
        "new_chars": trigger["new_chars"],
        "advice": advice["advice"],
        "model": advice.get("model"),
        "total_tokens": advice.get("total_tokens", 0),
        "latency_seconds": advice.get("latency_seconds"),
    }
    append_jsonl(SUGGESTIONS_PATH, suggestion)
    items = _pending()
    items.append(
        {
            "id": pending_id,
            "ts": iso_now(),
            "text": advice["advice"],
            "trigger": suggestion["trigger"],
        }
    )
    _save_pending(items)
    outcome["push"] = flush_pending(force_push=force_push, dry_run_push=dry_run_push)
    return outcome


def write_heartbeat(loop: int, processed_total: int) -> None:
    write_json_atomic(
        HEARTBEAT_PATH,
        {
            "ts": iso_now(),
            "pid": os.getpid(),
            "loop": loop,
            "processed_total": processed_total,
        },
    )


def run_loop(stop_event=None) -> None:
    config.ensure_dirs()
    loop = 0
    processed_total = 0
    interval = config.float_setting("LIFECOACH_POLL_SECONDS", 1.5)
    log("pipeline loop started", "pipeline")
    while stop_event is None or not stop_event.is_set():
        loop += 1
        try:
            records = scan_and_transcribe()
            processed_total += len(records)
            if loop % 8 == 0 or records:
                maybe_advise()
            else:
                flush_pending()
            write_heartbeat(loop, processed_total)
        except Exception as exc:  # noqa: BLE001 - keep the supervisor alive
            log(f"pipeline loop error: {type(exc).__name__}: {exc}", "pipeline")
        if stop_event is None:
            time.sleep(interval)
        else:
            stop_event.wait(interval)
    log("pipeline loop stopped", "pipeline")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Realtime voice coach pipeline")
    parser.add_argument("--once", action="store_true", help="scan once and exit")
    parser.add_argument("--force-advice", action="store_true", help="bypass text/time trigger")
    parser.add_argument(
        "--force-push", action="store_true", help="bypass quiet hours and rate limit"
    )
    parser.add_argument(
        "--dry-run-push",
        action="store_true",
        help="exercise trigger without calling Feishu",
    )
    args = parser.parse_args(argv)
    config.ensure_dirs()
    if args.once:
        records = scan_and_transcribe(once=True)
        outcome = maybe_advise(
            force=args.force_advice,
            force_push=args.force_push,
            dry_run_push=args.dry_run_push,
        )
        summary = {
            "transcribed": [
                {
                    "source": record["source"],
                    "text": record["text"],
                    "chars": record["chars"],
                    "audio_seconds": record["audio_seconds"],
                    "latency_seconds": record["latency_seconds"],
                    "transcribe_seconds": record["transcribe_seconds"],
                }
                for record in records
            ],
            "trigger": outcome["trigger"],
            "advice": outcome["generated"],
            "push": outcome["push"],
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if outcome["generated"] and outcome["generated"].get("ok"):
            return 0
        if args.force_advice and not (outcome["generated"] or {}).get("ok"):
            return 2
        return 0
    run_loop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
