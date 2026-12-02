#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "tests" / "runs"
PY = sys.executable
# Provide your own test clips: colon-separated paths, never commit real audio.
SOURCES = [
    Path(p) for p in os.environ.get(
        "LIFECOACH_TEST_WAVS", str(ROOT / "tests" / "sample_voice.wav")
    ).split(":") if p
]


def build_audio(target: Path) -> float:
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
    import wave

    with wave.open(str(target), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def main() -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RUNS / f"real_attempt_{stamp}"
    data_dir = run_dir / "data"
    inbox = data_dir / "inbox_audio"
    for path in (inbox, data_dir / "transcript", data_dir / "state", data_dir / "logs"):
        path.mkdir(parents=True, exist_ok=True)
    audio = run_dir / "e2e_72s_16k.wav"
    duration = build_audio(audio)
    target = inbox / "e2e_72s_16k.wav"
    target.write_bytes(audio.read_bytes())
    old = time.time() - 3
    os.utime(target, (old, old))

    env = os.environ.copy()
    for key in (
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_BASE_URL",
        "LIFECOACH_HUB",
        "LIFECOACH_ADVISOR_MODE",
        "FEISHU_BASE_URL",
    ):
        env.pop(key, None)
    env.update(
        {
            "LIFECOACH_HOME": str(ROOT),
            "LIFECOACH_DATA_DIR": str(data_dir),
            "LIFECOACH_INBOX": str(inbox),
            "LIFECOACH_TRANSCRIPT_DIR": str(data_dir / "transcript"),
            "LIFECOACH_STATE_DIR": str(data_dir / "state"),
            "LIFECOACH_LOG_DIR": str(data_dir / "logs"),
            "LIFECOACH_PROFILE": str(ROOT / "profile.md"),
            "LIFECOACH_ENV_FILE": str(Path.home() / "data/.env"),
            "LIFECOACH_ADVISOR_MODE": "deepseek",
            "LIFECOACH_FEISHU_ENABLED": "0",
            "LIFECOACH_FEEDER_ENABLED": "0",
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
    wall = time.time() - started
    transcript = []
    for path in sorted((data_dir / "transcript").glob("*.jsonl")):
        transcript.extend(
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    usage = []
    usage_path = data_dir / "usage.jsonl"
    if usage_path.exists():
        usage = [
            json.loads(line)
            for line in usage_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    pending = data_dir / "state" / "pending_advice.json"
    summary = {
        "run_dir": str(run_dir),
        "wall_seconds": round(wall, 3),
        "input_audio_seconds": round(duration, 3),
        "returncode": proc.returncode,
        "transcript": transcript[0] if transcript else None,
        "usage": usage,
        "pending_exists": pending.exists(),
        "stdout_tail": proc.stdout[-1500:],
        "stderr_tail": proc.stderr[-1000:],
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
