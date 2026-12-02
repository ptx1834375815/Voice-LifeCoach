from __future__ import annotations

import argparse
import os
import subprocess
import time
import uuid
import wave
from array import array
from collections import deque
from pathlib import Path
from typing import Iterable

from . import config
from .util import log, update_component


class Segmenter:
    """Energy VAD: 30 ms frames, 2 s silence closes a segment, <1.5 s discarded."""

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_ms: int = 30,
        silence_seconds: float = 2.0,
        min_seconds: float = 1.5,
        pre_roll_seconds: float = 0.45,
        max_seconds: float = 120.0,
        min_rms: float = 280.0,
        noise_multiplier: float = 2.5,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_samples = sample_rate * frame_ms // 1000
        self.frame_bytes = self.frame_samples * 2
        self.silence_frames = int(silence_seconds * 1000 / frame_ms)
        self.min_frames = int(min_seconds * 1000 / frame_ms)
        self.max_frames = int(max_seconds * 1000 / frame_ms)
        self.pre_roll_frames = max(1, int(pre_roll_seconds * 1000 / frame_ms))
        self.tail_keep_frames = max(1, int(0.2 * 1000 / frame_ms))
        self.min_rms = min_rms
        self.noise_multiplier = noise_multiplier
        self.noise_floor = 120.0
        self.pre_roll: deque[bytes] = deque(maxlen=self.pre_roll_frames)
        self.frames: list[bytes] = []
        self.in_speech = False
        self.voiced_run = 0
        self.silent_run = 0
        self.last_rms = 0.0

    @property
    def threshold(self) -> float:
        return max(self.min_rms, self.noise_floor * self.noise_multiplier)

    def _rms(self, frame: bytes) -> float:
        samples = array("h")
        samples.frombytes(frame)
        if not samples:
            return 0.0
        return (sum(value * value for value in samples) / len(samples)) ** 0.5

    def process(self, frame: bytes) -> list[bytes]:
        if len(frame) < self.frame_bytes:
            return []
        frame = frame[: self.frame_bytes]
        rms = self._rms(frame)
        self.last_rms = rms
        voice = rms >= self.threshold
        completed: list[bytes] = []

        if not self.in_speech:
            self.pre_roll.append(frame)
            if voice:
                self.voiced_run += 1
                if self.voiced_run >= 3:
                    self.in_speech = True
                    self.frames = list(self.pre_roll)
                    self.pre_roll.clear()
                    self.silent_run = 0
            else:
                self.voiced_run = 0
                self.noise_floor = 0.98 * self.noise_floor + 0.02 * rms
            return completed

        self.frames.append(frame)
        if voice:
            self.silent_run = 0
        else:
            self.silent_run += 1
            if self.silent_run >= self.silence_frames:
                completed.extend(self._finish())
        if self.in_speech and len(self.frames) >= self.max_frames:
            completed.extend(self._finish())
        return completed

    def _finish(self) -> list[bytes]:
        kept = self.frames
        if self.silent_run > 0:
            trim = max(0, self.silent_run - self.tail_keep_frames)
            if trim:
                kept = kept[:-trim]
        self.frames = []
        self.in_speech = False
        self.voiced_run = 0
        self.silent_run = 0
        self.pre_roll.clear()
        if len(kept) < self.min_frames:
            return []
        return [b"".join(kept)]

    def feed_frames(self, frames: Iterable[bytes]) -> list[bytes]:
        result: list[bytes] = []
        for frame in frames:
            result.extend(self.process(frame))
        return result


def write_wav(data: bytes, sample_rate: int = 16000) -> Path:
    config.ensure_dirs()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    name = f"mic_{stamp}_{uuid.uuid4().hex[:8]}.wav"
    tmp = config.INBOX_DIR / f".{name}.part-{uuid.uuid4().hex[:6]}"
    final = config.INBOX_DIR / name
    with wave.open(str(tmp), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(data)
    os.replace(tmp, final)
    return final


def capture(device: str, stop_event=None) -> None:
    segmenter = Segmenter(
        silence_seconds=config.float_setting("LIFECOACH_VAD_SILENCE", 2.0),
        min_seconds=config.float_setting("LIFECOACH_VAD_MIN", 1.5),
        pre_roll_seconds=config.float_setting("LIFECOACH_VAD_PREROLL", 0.45),
        min_rms=config.float_setting("LIFECOACH_VAD_RMS", 280.0),
    )
    command = [
        "arecord",
        "-q",
        "-D",
        device,
        "-f",
        "S16_LE",
        "-r",
        "16000",
        "-c",
        "1",
        "-t",
        "raw",
    ]
    backoff = 2.0
    while stop_event is None or not stop_event.is_set():
        log(f"starting microphone: {' '.join(command)}", "feeder")
        update_component("feeder", "starting", device)
        proc = None
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            update_component("feeder", "running", device)
            backoff = 2.0
            while stop_event is None or not stop_event.is_set():
                frame = proc.stdout.read(segmenter.frame_bytes)
                if not frame or len(frame) < segmenter.frame_bytes:
                    break
                for segment in segmenter.process(frame):
                    path = write_wav(segment, segmenter.sample_rate)
                    log(
                        f"microphone segment saved: {path.name} ({len(segment) / 32000:.1f}s)",
                        "feeder",
                    )
        except FileNotFoundError:
            update_component("feeder", "error", "arecord missing")
            log("arecord missing", "feeder")
        except Exception as exc:  # noqa: BLE001
            update_component("feeder", "error", f"{type(exc).__name__}: {exc}")
            log(f"microphone error: {type(exc).__name__}: {exc}", "feeder")
        finally:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if stop_event is not None and stop_event.is_set():
            break
        time.sleep(backoff)
        backoff = min(30.0, backoff * 2)
    update_component("feeder", "stopped", "")
    log("feeder stopped", "feeder")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Microphone VAD feeder")
    parser.add_argument(
        "--device",
        default=config.get_setting("LIFECOACH_ALSA_DEVICE", "plughw:1,0"),
    )
    args = parser.parse_args(argv)
    capture(args.device or "plughw:1,0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
