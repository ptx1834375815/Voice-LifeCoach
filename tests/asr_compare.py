#!/usr/bin/env python3
from __future__ import annotations

import argparse
import gc
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from faster_whisper import WhisperModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lifecoach import config  # noqa: E402
from lifecoach.transcribe import filter_repetition, load_audio  # noqa: E402


DEFAULT_LARGE = ROOT / "models" / "faster-whisper-large-v3-turbo-int8"

MODES: dict[str, dict[str, Any]] = {
    "baseline": {
        "vad_filter": False,
        "condition_previous": True,
        "no_speech": 0.6,
        "beam": 1,
        "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "no_repeat": 0,
        "normalize": False,
    },
    "cond_false": {
        "vad_filter": False,
        "condition_previous": False,
        "no_speech": 0.6,
        "beam": 1,
        "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        "no_repeat": 0,
        "normalize": False,
    },
    "vad_ns06": {
        "vad_filter": True,
        "condition_previous": False,
        "no_speech": 0.6,
        "beam": 5,
        "temperature": 0.0,
        "no_repeat": 3,
        "normalize": False,
    },
    "vad_nr3": {
        "vad_filter": True,
        "condition_previous": False,
        "no_speech": 0.8,
        "beam": 5,
        "temperature": 0.0,
        "no_repeat": 3,
        "normalize": False,
    },
    "vad_ns09": {
        "vad_filter": True,
        "condition_previous": False,
        "no_speech": 0.9,
        "beam": 5,
        "temperature": 0.0,
        "no_repeat": 3,
        "normalize": False,
    },
    "vad_norm": {
        "vad_filter": True,
        "condition_previous": False,
        "no_speech": 0.8,
        "beam": 5,
        "temperature": 0.0,
        "no_repeat": 3,
        "normalize": True,
    },
}


def _ffmpeg() -> str:
    return (
        config.get_setting("LIFECOACH_FFMPEG")
        or shutil.which("ffmpeg")
        or "ffmpeg"
    )


def _normalized_copy(source: Path, target_dir: Path) -> Path:
    target = target_dir / f"{source.stem}.dyn.wav"
    if target.exists():
        return target
    target_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            _ffmpeg(),
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-af",
            "dynaudnorm=f=150:g=15",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        check=True,
    )
    return target


def _long_clips() -> list[Path]:
    clips = []
    for path in sorted((ROOT / "inbox_audio/processed").rglob("xiaomi_*.m4a")):
        probe = subprocess.run(
            [
                shutil.which("ffprobe") or "/usr/bin/ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nk=1:nw=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            duration = float(probe.stdout.strip())
        except ValueError:
            duration = 0.0
        if duration >= 10:
            clips.append(path)
    return clips


def _run_mode(
    model: WhisperModel,
    clips: list[Path],
    mode_name: str,
    mode: dict[str, Any],
    run_dir: Path,
) -> list[dict[str, Any]]:
    rows = []
    for clip in clips:
        source = _normalized_copy(clip, run_dir / "norm") if mode["normalize"] else clip
        audio, duration = load_audio(source)
        started = time.monotonic()
        segments, info = model.transcribe(
            audio,
            language="zh",
            beam_size=int(mode["beam"]),
            condition_on_previous_text=bool(mode["condition_previous"]),
            without_timestamps=True,
            vad_filter=bool(mode["vad_filter"]),
            no_speech_threshold=float(mode["no_speech"]),
            temperature=mode["temperature"],
            no_repeat_ngram_size=int(mode["no_repeat"]),
        )
        raw_text = " ".join("".join(segment.text for segment in segments).split())
        text, repeat = filter_repetition(raw_text)
        row = {
            "clip": clip.name,
            "mode": mode_name,
            "audio_seconds": round(duration, 3),
            "chars": len(text),
            "raw_chars": len(raw_text),
            "transcribe_seconds": round(time.monotonic() - started, 3),
            "max_same_char_run": repeat["max_same_char_run"],
            "removed_chars": repeat["removed_chars"],
            "suppressed": repeat["suppressed"],
            "text": text,
            "raw_text": raw_text,
            "language": getattr(info, "language", None),
        }
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return rows


def _summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    modes = sorted({row["mode"] for row in rows})
    result = []
    for mode in modes:
        selected = [row for row in rows if row["mode"] == mode]
        result.append(
            {
                "mode": mode,
                "clips": len(selected),
                "chars": sum(row["chars"] for row in selected),
                "raw_chars": sum(row["raw_chars"] for row in selected),
                "transcribe_seconds": round(
                    sum(row["transcribe_seconds"] for row in selected), 3
                ),
                "suppressed": sum(bool(row["suppressed"]) for row in selected),
                "max_same_char_run": max(
                    row["max_same_char_run"] for row in selected
                ),
            }
        )
    return result


def _markdown(summary: list[dict[str, Any]]) -> str:
    lines = [
        "| 模式 | 片段 | 过滤后字数 | 原始字数 | 转写秒数 | 抑制片段 | 最长同字重复 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in summary:
        lines.append(
            f"| {row['mode']} | {row['clips']} | {row['chars']} | {row['raw_chars']} | "
            f"{row['transcribe_seconds']} | {row['suppressed']} | {row['max_same_char_run']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare faster-whisper models and decode settings")
    parser.add_argument("--model", default="medium")
    parser.add_argument("--model-path", default=None)
    parser.add_argument(
        "--modes",
        default="vad_nr3",
        help="comma-separated: baseline,cond_false,vad_ns06,vad_nr3,vad_ns09,vad_norm",
    )
    parser.add_argument("--clips", default=None, help="comma-separated filenames")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)

    model_ref = args.model_path
    if not model_ref and args.model == "large-v3-turbo" and DEFAULT_LARGE.exists():
        model_ref = str(DEFAULT_LARGE)
    model_ref = model_ref or args.model
    clips = _long_clips()
    if args.clips:
        wanted = {item.strip() for item in args.clips.split(",") if item.strip()}
        clips = [clip for clip in clips if clip.name in wanted]
    if args.limit:
        clips = clips[: args.limit]
    selected_modes = [item.strip() for item in args.modes.split(",") if item.strip()]
    unknown = [item for item in selected_modes if item not in MODES]
    if unknown:
        parser.error(f"unknown modes: {', '.join(unknown)}")
    if not clips:
        parser.error("no long xiaomi clips found")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.output or ROOT / f"tests/runs/asr_compare_{stamp}_{args.model}")
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"model={args.model} ref={model_ref} clips={len(clips)} dir={run_dir}", flush=True)

    load_started = time.monotonic()
    model = WhisperModel(
        model_ref,
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        local_files_only=True,
    )
    load_seconds = round(time.monotonic() - load_started, 3)
    rows: list[dict[str, Any]] = []
    try:
        for mode_name in selected_modes:
            rows.extend(_run_mode(model, clips, mode_name, MODES[mode_name], run_dir))
    finally:
        del model
        gc.collect()

    summary = _summary(rows)
    report = {
        "model": args.model,
        "model_ref": model_ref,
        "model_load_seconds": load_seconds,
        "clips": [str(clip) for clip in clips],
        "summary": summary,
        "rows": rows,
    }
    (run_dir / "results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    markdown = _markdown(summary)
    (run_dir / "report.md").write_text(markdown, encoding="utf-8")
    print(markdown, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
