#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PY="${LIFECOACH_PYTHON:-python3}"
exec "$PY" -m lifecoach.status "$@"
