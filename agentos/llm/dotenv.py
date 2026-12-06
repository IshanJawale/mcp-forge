"""Minimal `.env` loader and the status of the opt-in cloud provider (Baseten).

The key lives only in the gitignored `.env` (or the process environment). It is loaded into the Control API's
environment and handed to the gateway container by name (`docker run -e BASETEN_API_KEY`), so it never appears
on a command line, in an event, in a response or in the harness container.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "openai/gpt-oss-120b"
_PLACEHOLDERS = {"", "your-baseten-api-key", "changeme", "replace-me"}


def load_dotenv(path: Path | None = None) -> list[str]:
    """Load KEY=VALUE lines into os.environ without overriding variables that are already set. Returns the keys set."""
    path = path or ROOT / ".env"
    if not path.is_file():
        return []
    loaded: list[str] = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if value[:1] in {'"', "'"} and value[-1:] == value[:1] and len(value) >= 2:
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def baseten_key(environ: dict[str, str] | os._Environ[str] | None = None) -> str | None:
    key = (environ if environ is not None else os.environ).get("BASETEN_API_KEY", "").strip()
    return None if key.lower() in _PLACEHOLDERS else key


def cloud_provider_status(environ: dict[str, str] | os._Environ[str] | None = None) -> dict[str, object]:
    env = environ if environ is not None else os.environ
    configured = baseten_key(env) is not None
    return {
        "default": "local",
        "providers": [
            {"id": "local", "label": "Local GPU", "detail": "llama.cpp on this machine", "available": True},
            {"id": "baseten", "label": "Baseten cloud", "available": configured,
             "detail": env.get("BASETEN_MODEL") or DEFAULT_MODEL if configured else "set BASETEN_API_KEY in .env"},
        ],
    }
