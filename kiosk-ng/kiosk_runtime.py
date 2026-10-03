"""User-owned runtime files and timestamp handling, separate from installed code."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path


def user_data_dir():
    root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    directory = root / "ShiftKioskNG"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def parse_shift_start(value):
    # The legacy API uses naive agent_timestamp wall time, not server_received.
    # Only an explicit offset/Z is evidence that a UTC conversion is needed.
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()


def elapsed_seconds(start, now=None):
    now = now or datetime.now().astimezone()
    return (now.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds()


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
