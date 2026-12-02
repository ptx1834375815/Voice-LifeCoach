from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
import wave
from pathlib import Path
from typing import Any

from . import config

_MODEL = None
_MODEL_KEY: tuple[str, str, str] | None = None
_MODEL_LOAD_SECONDS = 0.0
_CONTENT_RE = re.compile(r"[0-9A-Za-z\u3040-\u30ff\u3400-\u9fff]")


def _longest_same_char_run(text: str) -> int:
    longest = 0
    current = 0
    previous = None
    for char in text:
        if char == previous:
            current += 1
        else:
            previous = char
            current = 1
        longest = max(longest, current)
    return longest


def filter_repetition(text: str) -> tuple[str, dict[str, Any]]:
    """Collapse pathological repeats while retaining the raw text at the caller."""
    raw = " ".join((text or "").split())
    cleaned = raw
    max_run = _longest_same_char_run(raw)
    for _ in range(2):
        previous = cleaned
        cleaned = re.sub(r"(.)\1{2,}", r"\1", cleaned)
        cleaned = re.sub(r"(\S{1,8})(?:\s+\1){2,}", r"\1", cleaned)
        cleaned = re.sub(r"(.{1,8}?)\1{2,}", r"\1", cleaned)
        cleaned = " ".join(cleaned.split())
        if cleaned == previous:
            break
    suppressed = bool(len(raw) >= 20 and len(cleaned) <= 2 and max_run >= 4)
    if suppressed:
        cleaned = ""
    return cleaned, {
        "raw_chars": len(raw),
        "filtered_chars": len(cleaned),
        "removed_chars": len(raw) - len(cleaned),
        "max_same_char_run": max_run,
        "suppressed": suppressed,
    }


def content_char_count(text: str) -> int:
    """Count language content only: no spaces, punctuation, or control characters."""
    return len(_CONTENT_RE.findall(text or ""))


def _ffmpeg() -> str:
    configured = config.get_setting("LIFECOACH_FFMPEG")
    if configured:
        return configured
    return shutil.which("ffmpeg") or "ffmpeg"


def _wav_params(path: Path) -> tuple[int, int, int, int]:
    with wave.open(str(path), "rb") as handle:
        return (
            handle.getnchannels(),
            handle.getsampwidth(),
            handle.getframerate(),
            handle.getnframes(),
        )


def to_16k_mono_wav(source: Path) -> tuple[Path, float]:
    """Return a 16 kHz mono PCM16 wav path and duration, converting only when needed."""
    source = source.resolve()
    try:
        channels, width, rate, frames = _wav_params(source)
        if channels == 1 and width == 2 and rate == 16000:
            return source, frames / 16000.0
    except (wave.Error, OSError, EOFError):
        pass

    digest = hashlib.sha1(
        f"{source}:{source.stat().st_mtime_ns}:{source.stat().st_size}".encode()
    ).hexdigest()[:12]
    target = config.STATE_DIR / "tmp" / f"{source.stem}.{digest}.16k.wav"
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [
        _ffmpeg(),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not target.exists():
        raise RuntimeError(
            f"ffmpeg conversion failed for {source.name}: {proc.stderr[-300:]}"
        )
    _, _, _, frames = _wav_params(target)
    return target, frames / 16000.0


def normalize_wav(source: Path) -> Path:
    """Create a dynaudnorm copy in state/tmp; never overwrite the source."""
    source = source.resolve()
    digest = hashlib.sha1(
        f"norm:{source}:{source.stat().st_mtime_ns}:{source.stat().st_size}".encode()
    ).hexdigest()[:12]
    target = config.STATE_DIR / "tmp" / f"{source.stem}.{digest}.norm.wav"
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [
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
    ]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not target.exists():
        raise RuntimeError(f"ffmpeg normalization failed: {proc.stderr[-300:]}")
    return target


def load_audio(path: Path, normalize: bool = False):
    import numpy as np

    wav_path, duration = to_16k_mono_wav(path)
    if normalize:
        wav_path = normalize_wav(wav_path)
        _, _, _, frames = _wav_params(wav_path)
        duration = frames / 16000.0
    with wave.open(str(wav_path), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, duration


def get_model():
    global _MODEL, _MODEL_KEY, _MODEL_LOAD_SECONDS
    name = config.get_setting("LIFECOACH_WHISPER_MODEL", "medium") or "medium"
    device = config.get_setting("LIFECOACH_WHISPER_DEVICE", "cpu") or "cpu"
    compute = config.get_setting("LIFECOACH_WHISPER_COMPUTE", "int8") or "int8"
    model_ref = config.get_setting("LIFECOACH_WHISPER_MODEL_PATH") or name
    if model_ref == "large-v3-turbo":
        local = config.ROOT / "models" / "faster-whisper-large-v3-turbo-int8"
        if local.exists():
            model_ref = str(local)
    key = (model_ref, device, compute)
    if _MODEL is not None and _MODEL_KEY == key:
        return _MODEL

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from faster_whisper import WhisperModel

    started = time.monotonic()
    kwargs: dict[str, Any] = {
        "device": device,
        "compute_type": compute,
        "local_files_only": True,
    }
    if device == "cpu":
        kwargs["cpu_threads"] = config.int_setting("LIFECOACH_WHISPER_THREADS", 2)
    _MODEL = WhisperModel(model_ref, **kwargs)
    _MODEL_KEY = key
    _MODEL_LOAD_SECONDS = time.monotonic() - started
    return _MODEL


def transcribe_file(path: Path) -> dict[str, Any]:
    model = get_model()
    audio, duration = load_audio(
        path, normalize=config.bool_setting("LIFECOACH_WHISPER_NORMALIZE", False)
    )
    beam_size = config.int_setting("LIFECOACH_WHISPER_BEAM", 5)
    vad_filter = config.bool_setting("LIFECOACH_WHISPER_VAD", True)
    no_speech = config.float_setting("LIFECOACH_WHISPER_NO_SPEECH_THRESHOLD", 0.8)
    temperature = config.float_setting("LIFECOACH_WHISPER_TEMPERATURE", 0.0)
    no_repeat = config.int_setting("LIFECOACH_WHISPER_NO_REPEAT_NGRAM", 3)
    started = time.monotonic()
    segments, info = model.transcribe(
        audio,
        language=config.get_setting("LIFECOACH_WHISPER_LANGUAGE", "zh"),
        beam_size=beam_size,
        condition_on_previous_text=config.bool_setting(
            "LIFECOACH_WHISPER_CONDITION_PREVIOUS", False
        ),
        without_timestamps=True,
        vad_filter=vad_filter,
        no_speech_threshold=no_speech,
        temperature=temperature,
        no_repeat_ngram_size=no_repeat,
    )
    raw_text = " ".join("".join(segment.text for segment in segments).split())
    text, repeat = filter_repetition(raw_text)
    return {
        "text": text,
        "raw_text": raw_text,
        "raw_chars": len(raw_text),
        "content_chars": content_char_count(text),
        "repeat_filter": repeat,
        "audio_seconds": round(duration, 3),
        "transcribe_seconds": round(time.monotonic() - started, 3),
        "model_load_seconds": round(_MODEL_LOAD_SECONDS, 3),
        "model": config.get_setting("LIFECOACH_WHISPER_MODEL", "medium") or "medium",
        "language": getattr(info, "language", None),
        "language_probability": round(
            float(getattr(info, "language_probability", 0.0)), 4
        ),
    }
