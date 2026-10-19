"""
ngtransport.py — the ONLY thing that differs from the old client.

The UI (main_kiosk.py) keeps its screens, its flow and its six endpoints. It
calls these functions instead of `requests` directly. Each one:

  1. asks the SYSTEM broker over the named pipe (the broker holds the device
     token and sets agent_username from the OS);
  2. if the broker is not reachable, permits the old DIRECT legacy call only
     when legacy_fallback is enabled (the default for existing packages).

Pipe acquisition retries before legacy fallback. Once connected, uncertain
delivery is retained by the UI queue rather than duplicated through legacy.

Drop-in signatures match the old client's helpers, so the UI diff stays tiny.
"""

from __future__ import annotations

import configparser
import ctypes
from ctypes import wintypes
import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.ini"
PIPE_NAME = r"\\.\pipe\ShiftKioskBroker"
CLIENT_VERSION = "3.0.0-ng"

_cfg = configparser.ConfigParser()
_cfg.read(CONFIG_FILE, encoding="utf-8")
SERVER_URL = _cfg.get("Server", "url", fallback="http://localhost:8000").rstrip("/")
API_KEY = _cfg.get("Server", "api_key", fallback="")
LEGACY_FALLBACK = _cfg.getboolean("Server", "legacy_fallback", fallback=True)
VERIFY_TLS = _cfg.getboolean("Server", "verify_tls", fallback=True)
TIMEOUT = _cfg.getint("Server", "timeout", fallback=8)
BROKER_TIMEOUT = _cfg.getfloat("Server", "broker_timeout", fallback=6.0)

USERNAME = os.getlogin()
HOSTNAME = socket.gethostname()

_log_cb = None


def set_logger(cb):
    global _log_cb
    _log_cb = cb


def _log(msg):
    if _log_cb:
        try:
            _log_cb(msg)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Broker channel
# --------------------------------------------------------------------------
def broker_available() -> bool:
    """Availability is established by opening the pipe, never cached or probed."""
    return True


def _open_broker_pipe():
    # Preserve Win32 ERROR_PIPE_BUSY instead of the CRT's ambiguous file errno.
    import msvcrt
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(PIPE_NAME, 0xC0000000, 0, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except OSError:
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle(handle)
        raise
    try:
        return os.fdopen(fd, "r+b", buffering=0)
    except OSError:
        os.close(fd)
        raise


def _broker_call(req: dict, timeout: float | None = None) -> dict | None:
    """Retry connection acquisition only; never replay a possibly sent event."""
    deadline = time.monotonic() + min(3.0, timeout or BROKER_TIMEOUT)
    while True:
        try:
            pipe = _open_broker_pipe()
            break
        except OSError as exc:
            missing = isinstance(exc, FileNotFoundError) or getattr(exc, "winerror", None) == 2
            busy = getattr(exc, "winerror", None) == 231
            remaining = deadline - time.monotonic()
            if (missing or busy) and remaining > 0:
                _log("[transport] pipe missing/retry" if missing else
                     "[transport] pipe busy/retry")
                time.sleep(min(0.15, remaining))
                continue
            result = "using legacy path" if LEGACY_FALLBACK else "device-only; direct transport disabled"
            _log(f"[transport] pipe missing after retry deadline - {result}" if missing else
                 f"[transport] pipe busy/retry deadline exhausted - {result}" if busy else
                 f"[transport] broker error opening pipe winerror={getattr(exc, 'winerror', None)} - {result}")
            return None
    try:
        with pipe:
            pipe.write((json.dumps(req) + "\n").encode("utf-8"))
            pipe.flush()
            buf = b""
            while b"\n" not in buf:
                chunk = pipe.read(65536)
                if not chunk:
                    break
                buf += chunk
            if not buf:
                raise ValueError("Empty broker response")
            result = json.loads(buf.decode("utf-8", "replace").strip())
            if not isinstance(result, dict):
                raise ValueError("Invalid broker response")
            return result
    except (OSError, ValueError) as exc:
        _log(f"[transport] broker error after connection type={type(exc).__name__}; delivery unknown")
        # The broker may already have accepted this event. Do not duplicate it
        # through legacy; the UI retains undelivered events in its existing queue.
        return {"ok": False, "error": "delivery unknown", "queued": False}


# --------------------------------------------------------------------------
# Direct fallback (identical wire format to the old client)
# --------------------------------------------------------------------------
def _ssl_ctx():
    return None if VERIFY_TLS else ssl._create_unverified_context()


def _direct(method: str, path: str, *, params=None, body=None, timeout=None,
            send_key=True):
    if not LEGACY_FALLBACK:
        _log(f"[transport] device-only broker unavailable; refused direct {method} {path}")
        return 0, "Device-only broker unavailable"
    url = f"{SERVER_URL}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {}
    if send_key and API_KEY:
        hdrs["X-API-Key"] = API_KEY
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        kw = {"timeout": timeout or TIMEOUT}
        ctx = _ssl_ctx()
        if ctx is not None:
            kw["context"] = ctx
        with urllib.request.urlopen(req, **kw) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw) if raw else None
            except Exception:
                return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return 0, str(e)


# --------------------------------------------------------------------------
# Public API — mirrors the old client's helpers
# --------------------------------------------------------------------------
def health() -> bool:
    r = _broker_call({"op": "get", "path": "/health"}, timeout=4)
    if r is not None:
        return bool(r.get("ok"))
    st, _ = _direct("GET", "/health", timeout=3, send_key=False)
    return st == 200


def send_status(payload: dict) -> tuple[bool, bool]:
    """Returns (delivered, queued).

    The broker owns the retry queue, so when it is reachable the UI never has to
    care about an outage. When it is not, we fall back to the old direct POST and
    the UI's own pending_queue keeps working exactly as before.
    """
    payload = dict(payload)
    payload.setdefault("client_version", CLIENT_VERSION)
    r = _broker_call({"op": "status", "payload": payload})
    if r is not None:
        _log(f"[transport] status via={r.get('via', 'broker')} "
             f"http={r.get('status')} queued={bool(r.get('queued'))}")
        if r.get("ok"):
            return True, False
        return False, bool(r.get("queued"))
    payload.setdefault("agent_username", USERNAME)
    payload.setdefault("agent_hostname", HOSTNAME)
    st, _ = _direct("POST", "/api/status", body=payload, timeout=5)
    _log(f"[transport] status via={'legacy-direct' if LEGACY_FALLBACK else 'device-only-unavailable'} "
         f"http={st} (no broker response)")
    return st == 200, False


def agent_lookup(username: str | None = None):
    """Resolve a Windows username to an agent_id.

    Returns (agent_id, http_status):
      * (int, 200)   — found
      * (None, 404)  — username not in the agents table
      * (None, 0)    — server/broker unreachable or transport error
      * (None, N)    — any other upstream HTTP error
    """
    username = username or USERNAME
    r = _broker_call({"op": "get", "path": "/api/agent-lookup",
                      "params": {"username": username}})
    if r is not None:
        status = int(r.get("status") or 0)
        agent_id = (r.get("body") or {}).get("agent_id") if r.get("ok") else None
        return agent_id, status
    st, body = _direct("GET", "/api/agent-lookup", params={"username": username})
    if st == 200 and isinstance(body, dict):
        return body.get("agent_id"), st
    return None, st


def shift_status(username: str | None = None):
    username = username or USERNAME
    r = _broker_call({"op": "get", "path": "/api/shift-status",
                      "params": {"username": username}})
    if r is not None:
        return r.get("body") if r.get("ok") else None
    st, body = _direct("GET", "/api/shift-status", params={"username": username})
    return body if st == 200 else None


def today_holiday():
    r = _broker_call({"op": "get", "path": "/api/today-holiday"}, timeout=5)
    if r is not None:
        b = (r.get("body") or {}) if r.get("ok") else {}
        return b.get("holiday", False), b.get("name", "")
    st, body = _direct("GET", "/api/today-holiday", timeout=4)
    if st == 200 and isinstance(body, dict):
        return body.get("holiday", False), body.get("name", "")
    return False, ""


def location_options(agent_id: int):
    r = _broker_call({"op": "get", "path": "/api/agent-location-options",
                      "params": {"agent_id": agent_id}})
    if r is not None:
        return r.get("body") if r.get("ok") else None
    st, body = _direct("GET", "/api/agent-location-options",
                       params={"agent_id": agent_id})
    return body if st == 200 else None


def diagnostics() -> dict:
    """For the support log and the smoke test."""
    r = _broker_call({"op": "ping"}, timeout=4)
    if r is None:
        return {"broker": False, "mode": "legacy-direct" if LEGACY_FALLBACK else "device-only-unavailable", "server": SERVER_URL,
                "username_source": "os.getlogin() (client-asserted)"}
    return {"broker": True, "mode": r.get("mode"), "queued": r.get("queued"),
            "device_id": r.get("device_id"),
            "identity": r.get("identity"), "server": SERVER_URL,
            "version": r.get("version"),
            "username_source": "named-pipe impersonation (OS-asserted)"}
