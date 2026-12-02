from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

from . import config
from .upload_server import detect_bind_host


def upload(path: Path, url: str, token: str) -> dict:
    data = path.read_bytes()
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/octet-stream",
            "X-Lifecoach-Token": token,
            "X-Filename": path.name,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upload one audio fragment")
    parser.add_argument("file")
    parser.add_argument("--url", default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument(
        "--port", type=int, default=config.int_setting("LIFECOACH_UPLOAD_PORT", 8787)
    )
    args = parser.parse_args(argv)
    host = args.host or detect_bind_host()
    url = args.url or f"http://{host}:{args.port}/upload"
    token = config.ensure_upload_token()
    result = upload(Path(args.file), url, token)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
