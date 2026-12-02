from __future__ import annotations

import os
import re
from pathlib import Path


ROOT = Path(os.environ.get("LIFECOACH_HOME", Path(__file__).resolve().parent.parent))
DATA_HOME = Path(os.environ.get("LIFECOACH_DATA_HOME", Path.home() / "data"))
DATA_DIR = Path(os.environ.get("LIFECOACH_DATA_DIR", ROOT))

INBOX_DIR = Path(os.environ.get("LIFECOACH_INBOX", DATA_DIR / "inbox_audio"))
TRANSCRIPT_DIR = Path(
    os.environ.get("LIFECOACH_TRANSCRIPT_DIR", DATA_DIR / "transcript")
)
STATE_DIR = Path(os.environ.get("LIFECOACH_STATE_DIR", DATA_DIR / "state"))
LOG_DIR = Path(os.environ.get("LIFECOACH_LOG_DIR", DATA_DIR / "logs"))
PROFILE_PATH = Path(os.environ.get("LIFECOACH_PROFILE", ROOT / "profile.md"))
ENV_FILE = Path(os.environ.get("LIFECOACH_ENV_FILE", DATA_HOME / ".env"))

AUDIO_EXTS = {".wav", ".flac", ".ogg", ".opus", ".mp3", ".m4a", ".aac", ".webm"}
_SECRET_RE = re.compile(r"^[\x21-\x7e]+$")


def ensure_dirs() -> None:
    for path in (INBOX_DIR, TRANSCRIPT_DIR, STATE_DIR, LOG_DIR):
        path.mkdir(parents=True, exist_ok=True)


def read_env_file(path: Path | None = None) -> dict[str, str]:
    path = path or ENV_FILE
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def get_setting(name: str, default: str | None = None) -> str | None:
    if name in os.environ:
        return os.environ[name]
    return read_env_file().get(name, default)


def get_secret(name: str, default: str | None = None) -> str | None:
    """Return a usable secret, preferring the managed env file over stale process env."""
    env_file_value = read_env_file().get(name)
    process_value = os.environ.get(name)
    for value in (env_file_value, process_value):
        value = (value or "").strip()
        if value and _SECRET_RE.fullmatch(value):
            return value
    return default


def secret_problem(name: str) -> str | None:
    """Return a safe diagnostic for an unusable secret without exposing its value."""
    env_file_value = read_env_file().get(name)
    process_value = os.environ.get(name)
    if not env_file_value and not process_value:
        return f"{name} missing"
    for label, value in (("env file", env_file_value), ("process env", process_value)):
        if not value:
            continue
        value = value.strip()
        if not value:
            continue
        if any(ord(char) > 127 for char in value):
            return f"{name} in {label} contains non-ASCII characters"
        if any(char.isspace() for char in value):
            return f"{name} in {label} contains whitespace"
    return None


def int_setting(name: str, default: int) -> int:
    try:
        return int(get_setting(name, str(default)) or default)
    except ValueError:
        return default


def float_setting(name: str, default: float) -> float:
    try:
        return float(get_setting(name, str(default)) or default)
    except ValueError:
        return default


def bool_setting(name: str, default: bool) -> bool:
    value = (get_setting(name, "1" if default else "0") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def ensure_upload_token() -> str:
    """Return LIFECOACH_TOKEN, creating it in the private env file if absent."""
    token_path = STATE_DIR / "upload_token"
    existing = get_secret("LIFECOACH_TOKEN")
    if not existing:
        try:
            existing = token_path.read_text(encoding="utf-8").strip()
        except OSError:
            existing = None
    if existing:
        return existing
    import secrets

    token = secrets.token_urlsafe(24)
    wrote_env = False
    try:
        ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        prefix = ""
        if ENV_FILE.exists() and ENV_FILE.stat().st_size:
            prefix = "" if ENV_FILE.read_text(encoding="utf-8").endswith("\n") else "\n"
        with ENV_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{prefix}LIFECOACH_TOKEN={token}\n")
        os.chmod(ENV_FILE, 0o600)
        wrote_env = True
    except OSError:
        pass
    if not wrote_env:
        try:
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(token + "\n", encoding="utf-8")
            os.chmod(token_path, 0o600)
        except OSError:
            pass
    os.environ["LIFECOACH_TOKEN"] = token
    return token


def redact(text: str) -> str:
    values: set[str] = set()
    for key in ("DEEPSEEK_API_KEY", "LIFECOACH_TOKEN", "FEISHU_APP_SECRET"):
        values.update(
            value
            for value in (os.environ.get(key), read_env_file().get(key))
            if value
        )
    for value in values:
        if value:
            text = text.replace(value, "<redacted>")
    return re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._-]+", r"\1<redacted>", text)
