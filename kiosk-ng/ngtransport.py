"""
ngtransport.py — the ONLY thing that differs from the old client.

The UI (main_kiosk.py) keeps its screens, its flow and its six endpoints. It
calls these functions instead of `requests` directly. Each one:

  1. asks the SYSTEM broker over the named pipe (the broker holds the device
     token and sets agent_username from the OS);
  2. if the broker is not reachable, falls back to a DIRECT call with the legacy
     key, exactly as the old client does today.

Rule 1 of the project is that an agent must never be blocked from starting a
shift. So every failure path here degrades; none of them raises into the UI.

Drop-in signatures match the old client's helpers, so the UI diff stays tiny.
"""

from __future__ import annotations

import configparser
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
VERIFY_TLS = _cfg.getboolean("Server", "verify_tls", fallback=True)
TIMEOUT = _cfg.getint("Server", "timeout", fallback=8)
BROKER_TIMEOUT = _cfg.getfloat("Server", "broker_timeout", fallback=6.0)

USERNAME = os.getlogin()
HOSTNAME = socket.gethostname()

_log_cb = None
_broker_down_until = 0.0          # simple circuit breaker, avoids a stall per call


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
    """Circuit-breaker state only.

    The previous version also tested `Path(PIPE_NAME).exists() is not None`,
    which is always True because .exists() returns a bool - a no-op check
    (independent review, finding 11). A named pipe cannot be probed reliably
    with Path.exists() anyway; the only honest test is to open it, which
    _broker_call does.
    """
    return time.time() >= _broker_down_until


def _broker_call(req: dict, timeout: float | None = None) -> dict | None:
    """One request/response over the named pipe. Returns None when unreachable."""
    global _broker_down_until
    if time.time() < _broker_down_until:
        return None
    deadline = time.time() + (timeout or BROKER_TIMEOUT)
    while True:
        try:
            # Opening the pipe as a file is enough for a byte-mode pipe.
            with open(PIPE_NAME, "r+b", buffering=0) as pipe:
                pipe.write((json.dumps(req) + "\n").encode("utf-8"))
                pipe.flush()
                buf = b""
                while b"\n" not in buf:
                    chunk = pipe.read(65536)
                    if not chunk:
                        break
                    buf += chunk
                if not buf:
                    return None
                return json.loads(buf.decode("utf-8", "replace").strip())
        except FileNotFoundError:
            _broker_down_until = time.time() + 30
            _log("[transport] broker pipe not present - using the legacy path")
            return None
        except OSError as exc:
            # ERROR_PIPE_BUSY: another instance is being served; retry briefly.
            if getattr(exc, "winerror", None) == 231 and time.time() < deadline:
                time.sleep(0.15)
                continue
            _broker_down_until = time.time() + 30
            _log(f"[transport] broker unavailable ({exc}) - using the legacy path")
            return None
        except Exception as exc:
            _log(f"[transport] broker error ({exc}) - using the legacy path")
            return None


# --------------------------------------------------------------------------
# Direct fallback (identical wire format to the old client)
# --------------------------------------------------------------------------
def _ssl_ctx():
    return None if VERIFY_TLS else ssl._create_unverified_context()


def _direct(method: str, path: str, *, params=None, body=None, timeout=None,
            send_key=True):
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
    _log(f"[transport] status via=legacy-direct http={st} (no broker response)")
    return st == 200, False


def agent_lookup(username: str | None = None):
    username = username or USERNAME
    r = _broker_call({"op": "get", "path": "/api/agent-lookup",
                      "params": {"username": username}})
    if r is not None:
        return (r.get("body") or {}).get("agent_id") if r.get("ok") else None
    st, body = _direct("GET", "/api/agent-lookup", params={"username": username})
    return (body or {}).get("agent_id") if st == 200 and isinstance(body, dict) else None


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
    if r is not None and r.get("ok"):
        b = r.get("body") or {}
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
        return {"broker": False, "mode": "legacy-direct", "server": SERVER_URL,
                "username_source": "os.getlogin() (client-asserted)"}
    return {"broker": True, "mode": r.get("mode"), "queued": r.get("queued"),
            "identity": r.get("identity"), "server": SERVER_URL,
            "version": r.get("version"),
            "username_source": "named-pipe impersonation (OS-asserted)"}
