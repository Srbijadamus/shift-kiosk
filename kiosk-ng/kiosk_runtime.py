"""User-owned runtime files, separate from installed code."""

import json
import os
from pathlib import Path


def user_data_dir():
    root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    directory = root / "ShiftKioskNG"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def migrate_pending_queue(legacy_file, user_file, username):
    if user_file.exists() or not legacy_file.exists():
        return 0
    items = json.loads(legacy_file.read_text(encoding="utf-8"))
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("Legacy pending queue is not an array of events")
    own_items = [item for item in items
                 if str(item.get("agent_username", "")).casefold() == username.casefold()]
    user_file.write_text(json.dumps(own_items, ensure_ascii=False), encoding="utf-8")
    return len(own_items)
