"""Settings and per-account storage locations."""

from __future__ import annotations

import json
import platform
import re
import uuid
from pathlib import Path

from platformdirs import user_data_dir

from . import APP_NAME
from .core import DEFAULT_MODEL, DEFAULT_PROMPT

DATA_DIR = Path(user_data_dir(APP_NAME, appauthor=False))
SETTINGS_FILE = DATA_DIR / "settings.json"

DEFAULTS = {
    "personal_api_key": "",
    "use_personal_key": False,
    "model": DEFAULT_MODEL,
    "chunk_min": 8,
    "pause_s": 10,
    "prompt": DEFAULT_PROMPT,
    # sign-in session (the team API key itself is never stored)
    "uid": "",
    "email": "",
    "refresh_token": "",
    "device_id": "",
}


def load_settings():
    s = dict(DEFAULTS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if not s["device_id"]:
        s["device_id"] = uuid.uuid4().hex
        save_settings(s)
    return s


def save_settings(s):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def device_name():
    return f"{platform.node() or 'computer'} ({platform.system()})"


def account_slug(s):
    if s.get("email"):
        return re.sub(r"[^a-z0-9]+", "_", s["email"].lower()).strip("_")
    return "local"


def jobs_root(s):
    p = DATA_DIR / "jobs" / account_slug(s)
    p.mkdir(parents=True, exist_ok=True)
    return p
