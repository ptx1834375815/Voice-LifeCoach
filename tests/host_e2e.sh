#!/usr/bin/env bash
# Run on the host, with network + ~/data/.env + hub-feishu available.
# This calls DeepSeek and sends a real message to the Feishu "生活提醒" group.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${LIFECOACH_PYTHON:-python3}"
exec "$PY" tests/real_attempt.py
