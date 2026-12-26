"""Resolve inputs for offline development scripts only. The player never needs these paths."""
import json
import os
from pathlib import Path

_LOCAL = Path(__file__).resolve().parents[1] / ".runtime"


def dev_path(name: str, default: str) -> Path:
    value = os.getenv(name)
    if not value:
        local = _LOCAL / "voice-dev.local.json"
        if local.is_file():
            value = json.loads(local.read_text(encoding="utf-8-sig")).get(name)
    return Path(value).expanduser().resolve() if value else _LOCAL / default
