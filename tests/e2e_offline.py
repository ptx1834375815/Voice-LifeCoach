#!/usr/bin/env python3
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
import wave
from array import array
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PY = sys.executable
RUNS = ROOT / "tests" / "runs"
# Provide your own test clips: colon-separated paths, never commit real audio.
SOURCES = [
    Path(p) for p in os.environ.get(
        "LIFECOACH_TEST_WAVS", str(ROOT / "tests" / "sample_voice.wav")
    ).split(":") if p
]


def build_audio(target: Path) -> float:
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [os.environ.get("FFMPEG_BIN", "ffmpeg"), "-nostdin", "-v", "error", "-y"]
    for source in SOURCES:
        command += ["-i", str(source)]
    command += [
        "-filter_complex",
        "[0:a][1:a]concat=n=2:v=0:a=1[out]",
        "-map",
        "[out]",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    subprocess.run(command, check=True)
    with wave.open(str(target), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def write_mock_hub(path: Path) -> None:
    path.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys
from datetime import datetime
with open(os.environ["MOCK_HUB_LOG"], "a", encoding="utf-8") as h:
    h.write(json.dumps({"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "argv": sys.argv[1:]}, ensure_ascii=False) + "\\n")
print("feishu 0 ok")
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def make_wav(path: Path, seconds: float = 3.0) -> None:
    frames = array("h")
    for i in range(int(16000 * seconds)):
        frames.append(int(1200 * math.sin(2 * math.pi * 440 * i / 16000)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(frames.tobytes())


def test_upload_storage(env: dict, sample: Path, inbox: Path) -> dict:
    code = (
        "import json;from pathlib import Path;"
        "from lifecoach.upload_server import store_audio;"
        f"body=Path({str(sample)!r}).read_bytes();"
        "print(json.dumps(store_audio(body,'upload_3s.wav','audio/wav'),ensure_ascii=False))"
    )
    proc = subprocess.run(
        [PY, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    result = (
        json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    )
    name = result.get("name")
    return {
        "returncode": proc.returncode,
        "result": result,
        "file_exists": bool(name and (inbox / name).exists()),
        "stderr": proc.stderr[-300:],
    }


def test_feishu_parser() -> dict:
    from lifecoach.feishu_voice import _audio_items, _extension

    response = {
        "items": [
            {
                "message_id": "om_user_1",
                "msg_type": "audio",
                "create_time": "1760000000000",
                "sender": {"sender_type": "user"},
                "body": {
                    "content": json.dumps({"file_key": "file_v3_1", "duration": 3200})
                },
            },
            {
                "message_id": "om_bot_1",
                "msg_type": "audio",
                "create_time": "1760000000001",
                "sender": {"sender_type": "app"},
                "body": {"content": json.dumps({"file_key": "file_bot"})},
            },
            {
                "message_id": "om_text",
                "msg_type": "text",
                "create_time": "1760000000002",
                "sender": {"sender_type": "user"},
                "body": {"content": json.dumps({"text": "hi"})},
            },
        ]
    }
    items = _audio_items(response)
    return {
        "audio_items": len(items),
        "file_key": items[0]["file_key"] if items else None,
        "opus_ext": _extension("audio/opus"),
        "m4a_ext": _extension("audio/mp4"),
        "pass": len(items) == 1
        and items[0]["file_key"] == "file_v3_1"
        and _extension("audio/opus") == ".opus",
    }


def main() -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RUNS / f"offline_{stamp}"
    data_dir = run_dir / "data"
    inbox = data_dir / "inbox_audio"
    for path in (inbox, data_dir / "transcript", data_dir / "state", data_dir / "logs"):
        path.mkdir(parents=True, exist_ok=True)

    audio = run_dir / "e2e_72s_16k.wav"
    duration = build_audio(audio)
    inbox_audio = inbox / "e2e_72s_16k.wav"
    inbox_audio.write_bytes(audio.read_bytes())
    old = time.time() - 3
    os.utime(inbox_audio, (old, old))
    input_mtime = inbox_audio.stat().st_mtime

    mock_hub = run_dir / "mock_hub.py"
    write_mock_hub(mock_hub)
    hub_log = run_dir / "mock_hub_calls.jsonl"

    env = os.environ.copy()
    env.update(
        {
            "LIFECOACH_HOME": str(ROOT),
            "LIFECOACH_DATA_HOME": str(run_dir / "no_home"),
            "LIFECOACH_DATA_DIR": str(data_dir),
            "LIFECOACH_INBOX": str(inbox),
            "LIFECOACH_TRANSCRIPT_DIR": str(data_dir / "transcript"),
            "LIFECOACH_STATE_DIR": str(data_dir / "state"),
            "LIFECOACH_LOG_DIR": str(data_dir / "logs"),
            "LIFECOACH_PROFILE": str(ROOT / "profile.md"),
            "LIFECOACH_ENV_FILE": str(run_dir / "empty.env"),
            "LIFECOACH_HUB": str(mock_hub),
            "MOCK_HUB_LOG": str(hub_log),
            "LIFECOACH_ADVISOR_MODE": "stub",
            "LIFECOACH_FEISHU_ENABLED": "0",
            "LIFECOACH_FEEDER_ENABLED": "0",
            "LIFECOACH_TOKEN": "test-token-not-real",
            "HF_HUB_OFFLINE": "1",
        }
    )
    started = time.time()
    proc = subprocess.run(
        [PY, "-m", "lifecoach.pipeline", "--once", "--force-advice", "--force-push"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    pipeline_wall = time.time() - started

    transcript_files = sorted((data_dir / "transcript").glob("*.jsonl"))
    transcript_rows = []
    for path in transcript_files:
        transcript_rows.extend(
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    suggestions = (
        [
            json.loads(line)
            for line in (data_dir / "suggestions.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        if (data_dir / "suggestions.jsonl").exists()
        else []
    )
    usage = (
        [
            json.loads(line)
            for line in (data_dir / "usage.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        if (data_dir / "usage.jsonl").exists()
        else []
    )
    hub_calls = (
        [
            json.loads(line)
            for line in hub_log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if hub_log.exists()
        else []
    )

    sample = run_dir / "upload_3s.wav"
    make_wav(sample)
    upload_test = test_upload_storage(env, sample, inbox)
    feishu_test = test_feishu_parser()

    transcript = transcript_rows[0] if transcript_rows else {}
    hub_ts = datetime.fromisoformat(hub_calls[0]["ts"]) if hub_calls else None
    e2e_latency = (
        round(hub_ts.timestamp() - input_mtime, 3) if hub_ts is not None else None
    )
    checks = {
        "pipeline_exit_0": proc.returncode == 0,
        "real_whisper_transcript": len(transcript.get("text", "")) >= 200,
        "advice_4_lines": bool(
            suggestions and len(suggestions[0].get("advice", "").splitlines()) == 4
        ),
        "stub_usage_recorded": bool(usage and usage[0].get("offline_stub")),
        "hub_called_life": bool(hub_calls and hub_calls[0]["argv"][:1] == ["--life"]),
        "hub_text_has_4_lines": bool(
            hub_calls and len(hub_calls[0]["argv"][1].splitlines()) == 5
        ),
        "upload_storage_ok": upload_test["returncode"] == 0
        and upload_test["file_exists"],
        "feishu_parser_ok": feishu_test["pass"],
    }
    summary = {
        "run_dir": str(run_dir),
        "pipeline_returncode": proc.returncode,
        "pipeline_wall_seconds": round(pipeline_wall, 3),
        "input_audio_seconds": round(duration, 3),
        "transcript": transcript,
        "suggestions": suggestions,
        "usage": usage,
        "hub_calls": hub_calls,
        "upload_test": upload_test,
        "feishu_parser_test": feishu_test,
        "e2e_latency_seconds": e2e_latency,
        "checks": checks,
        "stderr_tail": proc.stderr[-1000:],
        "stdout_tail": proc.stdout[-1200:],
        "note": "sandbox disallows sockets; DeepSeek and Feishu HTTP calls are stubbed/unit-tested, not live.",
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
