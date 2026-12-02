from __future__ import annotations

import os
import signal
import threading

from . import config
from .feishu_voice import run_loop as feishu_loop
from .pipeline import run_loop
from .upload_server import detect_bind_host, serve
from .util import iso_now, log, update_component, write_json_atomic


PID_PATH = config.STATE_DIR / "supervisor.pid"


def _upload_thread() -> None:
    token = config.ensure_upload_token()
    host = detect_bind_host()
    port = config.int_setting("LIFECOACH_UPLOAD_PORT", 8787)
    try:
        serve(host, port, token)
    except Exception as exc:  # noqa: BLE001
        update_component("upload", "error", f"{type(exc).__name__}: {exc}")
        log(f"upload thread stopped: {type(exc).__name__}: {exc}", "supervisor")


def _feishu_enabled() -> bool:
    if not config.bool_setting("LIFECOACH_FEISHU_ENABLED", True):
        return False
    return bool(config.get_setting("FEISHU_APP_ID") and config.get_setting("FEISHU_APP_SECRET"))


def main() -> int:
    config.ensure_dirs()
    stop_event = threading.Event()

    def _stop(signum, frame):  # noqa: ARG001
        log(f"signal {signum}; stopping", "supervisor")
        stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    write_json_atomic(
        PID_PATH,
        {"pid": os.getpid(), "started_at": iso_now(), "status": "running"},
    )
    threads: list[threading.Thread] = []
    if config.bool_setting("LIFECOACH_UPLOAD_ENABLED", True):
        thread = threading.Thread(target=_upload_thread, name="upload", daemon=True)
        thread.start()
        threads.append(thread)
    else:
        update_component("upload", "disabled", "")

    if _feishu_enabled():
        interval = config.float_setting("LIFECOACH_FEISHU_POLL_SECONDS", 20.0)
        update_component("feishu", "starting", f"interval={interval:g}s")
        log(f"feishu voice poll thread enabled ({interval:g}s interval)", "supervisor")
        thread = threading.Thread(
            target=feishu_loop, args=(stop_event,), name="feishu", daemon=True
        )
        thread.start()
        threads.append(thread)
    else:
        update_component("feishu", "disabled", "no credentials or LIFECOACH_FEISHU_ENABLED=0")

    # Microphone capture is intentionally off by default: the user records on phone/recorder.
    if config.bool_setting("LIFECOACH_FEEDER_ENABLED", False):
        from .feeder import capture

        device = config.get_setting("LIFECOACH_ALSA_DEVICE", "plughw:1,0") or "plughw:1,0"
        thread = threading.Thread(
            target=capture, args=(device, stop_event), name="feeder", daemon=True
        )
        thread.start()
        threads.append(thread)
    else:
        update_component("feeder", "disabled", "microphone entry not used")

    update_component("supervisor", "running", f"pid={os.getpid()}")
    log("supervisor started", "supervisor")
    try:
        run_loop(stop_event)
    finally:
        stop_event.set()
        for thread in threads:
            thread.join(timeout=3)
        for name in ("upload", "feishu", "feeder"):
            update_component(name, "stopped", "")
        update_component("supervisor", "stopped", "")
        write_json_atomic(
            PID_PATH,
            {"pid": os.getpid(), "started_at": iso_now(), "status": "stopped"},
        )
        log("supervisor stopped", "supervisor")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
