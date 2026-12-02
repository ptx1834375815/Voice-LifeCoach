from __future__ import annotations

import argparse
import json
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .transcribe import to_16k_mono_wav
from .util import (
    append_jsonl,
    iso_now,
    log,
    read_json,
    update_component,
    write_json_atomic,
)


STATE_PATH = config.STATE_DIR / "feishu_poll.json"
SEEN_PATH = config.STATE_DIR / "feishu_seen.json"
AUDIO_DIR = config.DATA_DIR / "feishu_audio"

_token_cache: dict[str, Any] = {"token": None, "expires_at": 0.0}


def _base() -> str:
    base = (config.get_setting("FEISHU_BASE_URL", "https://open.feishu.cn") or "").rstrip("/")
    return base if base.endswith("/open-apis") else base + "/open-apis"


def _credentials() -> tuple[str, str]:
    return (
        config.get_secret("FEISHU_APP_ID", "") or "",
        config.get_secret("FEISHU_APP_SECRET", "") or "",
    )


def _me() -> dict[str, Any]:
    path = Path(
        config.get_setting(
            "LIFECOACH_FEISHU_ME",
            str(Path.home() / ".lifecoach/feishu_me.json"),
        )
    )
    return read_json(path, {})


def tenant_token(force: bool = False) -> str:
    if not force and _token_cache["token"] and time.time() < _token_cache["expires_at"]:
        return str(_token_cache["token"])
    app_id, app_secret = _credentials()
    if not app_id or not app_secret:
        raise RuntimeError("FEISHU_APP_ID / FEISHU_APP_SECRET missing")
    payload = json.dumps({"app_id": app_id, "app_secret": app_secret}).encode()
    request = urllib.request.Request(
        _base() + "/auth/v3/tenant_access_token/internal",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode("utf-8"))
    if body.get("code") != 0 or not body.get("tenant_access_token"):
        raise RuntimeError(f"tenant token failed: code={body.get('code')} msg={body.get('msg')}")
    _token_cache["token"] = body["tenant_access_token"]
    _token_cache["expires_at"] = time.time() + int(body.get("expire", 7200)) - 120
    return str(body["tenant_access_token"])


def _request_json(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    token = tenant_token()
    url = _base() + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def list_messages(chat_id: str, start_time: int, page_size: int = 50) -> dict[str, Any]:
    return _request_json(
        "/im/v1/messages",
        {
            "container_id_type": "chat",
            "container_id": chat_id,
            "start_time": str(start_time),
            "sort_type": "ByCreateTimeAsc",
            "page_size": str(page_size),
        },
    )


def download_resource(message_id: str, file_key: str) -> tuple[bytes, str]:
    token = tenant_token()
    path = (
        f"/im/v1/messages/{urllib.parse.quote(message_id)}/resources/{urllib.parse.quote(file_key)}"
    )
    url = _base() + path + "?" + urllib.parse.urlencode({"type": "file"})
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.read(), response.headers.get("Content-Type", "application/octet-stream")
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", errors="ignore")
        raise RuntimeError(f"download HTTP {exc.code}: {detail}") from exc


def _ms(value: Any) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return number * 1000 if 0 < number < 10**11 else number


def _audio_items(response: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for item in response.get("items", []) or []:
        if item.get("msg_type") != "audio":
            continue
        sender = item.get("sender") or {}
        if sender.get("sender_type") == "app":
            continue
        try:
            content = json.loads((item.get("body") or {}).get("content") or "{}")
        except ValueError:
            content = {}
        file_key = content.get("file_key") or content.get("fileKey")
        if not file_key:
            continue
        items.append(
            {
                "message_id": item.get("message_id"),
                "file_key": file_key,
                "create_time": _ms(item.get("create_time")),
                "duration_ms": content.get("duration"),
            }
        )
    return items


def _extension(content_type: str, filename: str | None = None) -> str:
    mapping = {
        "audio/opus": ".opus",
        "audio/ogg": ".opus",
        "audio/mpeg": ".mp3",
        "audio/mp4": ".m4a",
        "audio/x-m4a": ".m4a",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/webm": ".webm",
    }
    if filename and Path(filename).suffix:
        return Path(filename).suffix.lower()
    return mapping.get(content_type.split(";")[0].strip().lower(), ".opus")


def _seen() -> list[str]:
    value = read_json(SEEN_PATH, [])
    return value if isinstance(value, list) else []


def _poll_state() -> dict[str, Any]:
    value = read_json(STATE_PATH, {})
    return value if isinstance(value, dict) else {}


def poll_once(probe: bool = False) -> dict[str, Any]:
    """Download new audio messages from the bot private chat into inbox_audio."""
    me = _me()
    chat_id = config.get_setting("LIFECOACH_FEISHU_CHAT_ID") or me.get("chat_id")
    if not chat_id:
        raise RuntimeError("feishu chat_id missing")
    state = _poll_state()
    now_ms = int(time.time() * 1000)
    last_ms = int(state.get("last_create_time", 0) or 0)
    start_ms = last_ms + 1 if last_ms else now_ms - 10 * 60 * 1000
    response = list_messages(str(chat_id), max(0, start_ms // 1000), page_size=50)
    if response.get("code") != 0:
        raise RuntimeError(
            f"list messages failed: code={response.get('code')} msg={response.get('msg')}"
        )
    items = _audio_items(response)
    if probe:
        return {"ok": True, "audio_items": len(items), "code": response.get("code")}
    seen = _seen()
    downloaded = []
    all_times = []
    for raw_item in response.get("items", []) or []:
        all_times.append(_ms(raw_item.get("create_time")))
    max_time = max([last_ms] + all_times)
    for item in sorted(items, key=lambda row: row["create_time"]):
        message_id = item["message_id"]
        max_time = max(max_time, item["create_time"])
        if not message_id or message_id in seen:
            continue
        blob, content_type = download_resource(message_id, item["file_key"])
        ext = _extension(content_type)
        stamp = datetime.fromtimestamp(item["create_time"] / 1000).astimezone()
        original_dir = AUDIO_DIR / stamp.strftime("%Y-%m-%d")
        original_dir.mkdir(parents=True, exist_ok=True)
        original = original_dir / f"feishu_{message_id}{ext}"
        original.write_bytes(blob)
        wav, duration = to_16k_mono_wav(original)
        config.ensure_dirs()
        final = config.INBOX_DIR / f"feishu_{stamp:%Y%m%d_%H%M%S}_{message_id[-8:]}.wav"
        if final.exists():
            final = (
                config.INBOX_DIR
                / f"feishu_{stamp:%Y%m%d_%H%M%S}_{message_id[-8:]}_{int(time.time())}.wav"
            )
        part = final.with_name(f".{final.name}.part-{message_id[-6:]}")
        shutil.copyfile(wav, part)
        os.replace(part, final)
        os.utime(final, (item["create_time"] / 1000, item["create_time"] / 1000))
        seen.append(message_id)
        downloaded.append(
            {
                "message_id": message_id,
                "original": str(original),
                "wav": str(final),
                "audio_seconds": round(duration, 3),
                "create_time": stamp.isoformat(timespec="seconds"),
                "content_type": content_type,
            }
        )
        append_jsonl(
            config.DATA_DIR / "feishu_audio.jsonl",
            {
                "ts": iso_now(),
                "message_id": message_id,
                "file": str(final),
                "audio_seconds": round(duration, 3),
                "created": stamp.isoformat(timespec="seconds"),
                "content_type": content_type,
            },
        )
        log(f"feishu voice downloaded: {final.name} ({duration:.1f}s)", "feishu")
    write_json_atomic(SEEN_PATH, seen[-200:])
    write_json_atomic(
        STATE_PATH,
        {"last_create_time": max(max_time, last_ms), "updated_at": iso_now()},
    )
    return {"ok": True, "downloaded": downloaded, "audio_items": len(items)}


def run_loop(stop_event=None) -> None:
    interval = config.float_setting("LIFECOACH_FEISHU_POLL_SECONDS", 20.0)
    backoff = interval
    update_component("feishu", "starting", "")
    while stop_event is None or not stop_event.is_set():
        try:
            result = poll_once()
            if result.get("downloaded"):
                log(
                    f"feishu poll downloaded {len(result['downloaded'])} audio message(s)",
                    "feishu",
                )
            update_component("feishu", "running", f"last poll {iso_now()}")
            backoff = interval
        except Exception as exc:  # noqa: BLE001 - backup channel must not stop main loop
            update_component("feishu", "error", f"{type(exc).__name__}: {exc}")
            log(f"feishu poll failed: {type(exc).__name__}: {exc}", "feishu")
            backoff = min(300.0, max(interval, backoff * 2))
        if stop_event is None:
            time.sleep(backoff)
        else:
            stop_event.wait(backoff)
    update_component("feishu", "stopped", "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Poll Feishu bot private chat for voice messages")
    parser.add_argument(
        "--probe", action="store_true", help="check token/list/download permission once"
    )
    parser.add_argument("--loop", action="store_true")
    args = parser.parse_args(argv)
    config.ensure_dirs()
    try:
        result = poll_once(probe=args.probe)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.loop:
            run_loop()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(
            json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
