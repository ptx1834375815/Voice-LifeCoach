#!/usr/bin/env bash
# Rotate LIFECOACH_TOKEN atomically in the env file; never print the token.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${LIFECOACH_PYTHON:-python3}"
ENV_FILE="${LIFECOACH_ENV_FILE:-$HOME/.config/lifecoach/.env}"

"$PY" - "$ENV_FILE" <<'PYCODE'
import os
import secrets
import sys
import tempfile
from pathlib import Path

path = Path(sys.argv[1]).expanduser()
path.parent.mkdir(parents=True, exist_ok=True)
token = secrets.token_urlsafe(32)
try:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
except FileNotFoundError:
    lines = []

found = False
updated = []
for line in lines:
    if line.strip().startswith("LIFECOACH_TOKEN=") and not line.lstrip().startswith("#"):
        if not found:
            updated.append(f"LIFECOACH_TOKEN={token}")
            found = True
        continue
    updated.append(line)
if not found:
    updated.append(f"LIFECOACH_TOKEN={token}")

fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(updated).rstrip("\n") + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp_name, 0o600)
    os.replace(tmp_name, path)
except BaseException:
    try:
        os.unlink(tmp_name)
    except OSError:
        pass
    raise
PYCODE

echo "LIFECOACH_TOKEN rotated in $ENV_FILE (value not printed)."
echo "New token takes effect without restart on this version; keep the supervisor running."
echo "Phone: run android/update_token.sh in Termux, paste the token at the hidden prompt."
echo "If the running host still uses the old supervisor code, restart it once: ./stop.sh && ./start.sh"
