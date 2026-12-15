"""Where the records of one game account live in the data directory: config/android/accounts/<key>/<name>
(record_path), <key> the account key (android.account.account_key). Moved verbatim from android.account, which
re-exports these names (the same objects)."""
from __future__ import annotations

from pathlib import Path
import re

KEY_HEX = 16
KEY_FORM = re.compile(r"[0-9a-f]{%d}" % KEY_HEX)
ACCOUNTS_DIR = ("config", "android", "accounts")


def record_path(root, key, name) -> Path:
    """Where the record ``name`` of the account ``key`` lives in the data directory ``root``."""
    if not isinstance(key, str) or not KEY_FORM.fullmatch(key):
        raise ValueError("游戏账号的记录键无效")
    return Path(root).joinpath(*ACCOUNTS_DIR, key, name)
