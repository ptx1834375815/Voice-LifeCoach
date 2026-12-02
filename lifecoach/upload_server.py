from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import socket
import subprocess
import time
import uuid
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import config
from .util import log, update_component


# Token-protected delivery of the phone-side install scripts (android/ directory).
ANDROID_DIR = config.ROOT / "android"
_ANDROID_NAME_RE = re.compile(r"^[\w.\-]+$")  # no slashes / traversal; \w covers CJK in str patterns
_ANDROID_MAX_BYTES = 2 * 1024 * 1024
_ANDROID_TYPES = {
    ".sh": "text/x-shellscript; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


CONTENT_EXT = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
}


def detect_bind_host() -> str:
    configured = config.get_setting("LIFECOACH_UPLOAD_HOST")
    if configured:
        return configured
    try:
        proc = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=3)
        for line in proc.stdout.splitlines():
            line = line.strip()
            if line and not line.startswith("100.64."):
                return line
            if line:
                return line
    except Exception:  # noqa: BLE001
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        address = sock.getsockname()[0]
        sock.close()
        if address and not address.startswith("127."):
            return address
    except OSError:
        pass
    return "127.0.0.1"


def sanitize_name(name: str) -> str:
    name = Path(name).name.strip()
    name = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", name)
    name = name.strip("._") or "upload.wav"
    return name[:120]


def parse_multipart(body: bytes, content_type: str) -> tuple[bytes, str | None]:
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    if not message.is_multipart():
        raise ValueError("not multipart")
    for part in message.iter_parts():
        filename = part.get_filename()
        payload = part.get_payload(decode=True)
        if payload:
            return payload, filename
    raise ValueError("multipart has no file part")


def store_audio(body: bytes, filename: str | None, content_type: str) -> dict:
    if not filename:
        filename = time.strftime("upload_%Y%m%d_%H%M%S") + CONTENT_EXT.get(
            content_type.split(";")[0].strip().lower(), ""
        )
    filename = sanitize_name(filename)
    suffix = Path(filename).suffix.lower()
    if suffix not in config.AUDIO_EXTS:
        if body.startswith(b"RIFF") and body[8:12] == b"WAVE":
            filename = Path(filename).stem + ".wav"
            suffix = ".wav"
        else:
            raise ValueError("unsupported audio extension")

    config.ensure_dirs()
    final = config.INBOX_DIR / filename
    if final.exists():
        final = (
            config.INBOX_DIR
            / f"{final.stem}.{time.strftime('%H%M%S')}.{uuid.uuid4().hex[:6]}{suffix}"
        )
    part = config.INBOX_DIR / f".{final.name}.part-{uuid.uuid4().hex[:6]}"
    with part.open("wb") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(part, 0o600)
    os.replace(part, final)
    log(f"upload accepted: {final.name} ({len(body)} bytes)", "upload")
    return {"ok": True, "name": final.name, "bytes": len(body)}


class UploadHandler(BaseHTTPRequestHandler):
    server_version = "LifeCoachUpload/0.1"
    token = ""
    max_bytes = 100 * 1024 * 1024

    def log_message(self, fmt: str, *args) -> None:
        message = re.sub(r"(?i)(token=)[^&\s]+", r"\1<redacted>", fmt % args)
        log(f"{self.client_address[0]} {message}", "upload")

    def _send(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self, query: dict[str, list[str]]) -> bool:
        supplied = self.headers.get("X-Lifecoach-Token", "")
        if not supplied and query.get("token"):
            supplied = query["token"][0]
        current = config.get_secret("LIFECOACH_TOKEN") or self.token
        return bool(supplied) and hmac.compare_digest(supplied, current)

    def _android_list(self, parsed) -> None:
        query = parse_qs(parsed.query)
        if not self._authorized(query):
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        names: list[str] = []
        if ANDROID_DIR.is_dir():
            for item in sorted(ANDROID_DIR.iterdir()):
                if not item.is_file() or item.name.startswith("."):
                    continue
                if ".bak" in item.name or item.suffix.lower() == ".zip":
                    continue
                names.append(item.name)
        self._send(200, {"ok": True, "files": names})

    def _serve_android(self, parsed) -> None:
        query = parse_qs(parsed.query)
        if not self._authorized(query):
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        raw = parsed.path[len("/android/") :]
        # 客户端可能百分号编码，也可能直接发原始 UTF-8 字节（被按 latin-1 解码），两者都试
        candidates = [unquote(raw)]
        try:
            candidates.append(raw.encode("latin-1").decode("utf-8"))
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        resolved_dir = ANDROID_DIR.resolve()
        for name in dict.fromkeys(candidates):
            if not _ANDROID_NAME_RE.fullmatch(name):
                continue
            target = ANDROID_DIR / name
            try:
                if not target.is_file() or target.resolve().parent != resolved_dir:
                    continue
                data = target.read_bytes()
            except OSError:
                continue
            if len(data) > _ANDROID_MAX_BYTES:
                self._send(413, {"ok": False, "error": "too large"})
                return
            self.send_response(200)
            self.send_header(
                "Content-Type", _ANDROID_TYPES.get(target.suffix.lower(), "application/octet-stream")
            )
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        if parsed.path == "/health":
            self._send(200, {"ok": True})
            return
        if parsed.path in ("/android", "/android/"):
            self._android_list(parsed)
            return
        if parsed.path.startswith("/android/"):
            self._serve_android(parsed)
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        if parsed.path != "/upload":
            self._send(404, {"ok": False, "error": "not found"})
            return
        query = parse_qs(parsed.query)
        if not self._authorized(query):
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            self._send(411, {"ok": False, "error": "Content-Length required"})
            return
        if length > self.max_bytes:
            self._send(413, {"ok": False, "error": "too large"})
            return
        body = self.rfile.read(length)
        if len(body) != length:
            self._send(400, {"ok": False, "error": "incomplete body"})
            return

        filename = None
        content_type = self.headers.get("Content-Type", "application/octet-stream")
        try:
            if content_type.lower().startswith("multipart/form-data"):
                body, filename = parse_multipart(body, content_type)
            else:
                filename = self.headers.get("X-Filename") or (query.get("name") or [None])[0]
        except ValueError as exc:
            self._send(400, {"ok": False, "error": str(exc)})
            return

        try:
            result = store_audio(body, filename, content_type)
        except ValueError as exc:
            self._send(415, {"ok": False, "error": str(exc)})
            return
        self._send(200, result)


def serve(host: str, port: int, token: str) -> None:
    if host == "0.0.0.0" and not config.bool_setting("LIFECOACH_UPLOAD_ALLOW_ANY", False):
        raise RuntimeError("refusing 0.0.0.0; bind a LAN or tailscale address")
    UploadHandler.token = token
    UploadHandler.max_bytes = config.int_setting("LIFECOACH_UPLOAD_MAX_MB", 100) * 1024 * 1024
    httpd = ThreadingHTTPServer((host, port), UploadHandler)
    httpd.daemon_threads = True
    log(f"upload server listening on {host}:{port}", "upload")
    update_component("upload", "running", f"{host}:{port}")
    try:
        httpd.serve_forever(poll_interval=1.0)
    finally:
        httpd.server_close()
        update_component("upload", "stopped", "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Token-protected phone upload endpoint")
    parser.add_argument("--host", default=None)
    parser.add_argument(
        "--port", type=int, default=config.int_setting("LIFECOACH_UPLOAD_PORT", 8787)
    )
    args = parser.parse_args(argv)
    config.ensure_dirs()
    token = config.ensure_upload_token()
    host = args.host or detect_bind_host()
    try:
        serve(host, args.port, token)
    except Exception as exc:  # noqa: BLE001
        update_component("upload", "error", f"{type(exc).__name__}: {exc}")
        log(f"upload server failed: {type(exc).__name__}: {exc}", "upload")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
