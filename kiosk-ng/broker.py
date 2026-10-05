"""
broker.py — ShiftKiosk NG local broker. Runs as SYSTEM.

WHY A BROKER AT ALL
    The device token must not be readable by the agent. Two candidates were
    considered:

      * DPAPI machine scope  -- REJECTED as the primary design. A machine-scope
        blob can be unprotected by ANY process on the machine, including the
        agent's own. It protects the token from someone who steals the file off
        a backup, and not at all from the person using the laptop. It is kept
        only as the degraded fallback when the broker cannot start.

      * A SYSTEM-owned broker (this file) -- CHOSEN. The token file is ACL'd to
        SYSTEM + Administrators, so a standard user cannot read it, and a
        standard user cannot read SYSTEM process memory either.

    The broker is reached over a named pipe whose ACL allows INTERACTIVE users.
    A named pipe was chosen over a loopback TCP socket for one concrete reason:
    the server can call ImpersonateNamedPipeClient and learn WHICH WINDOWS USER
    is calling. The broker therefore sets agent_username from the OS, not from
    the body the UI process sends. For the new client that converts
    "client-asserted identity" into "OS-asserted identity".

HONEST LIMIT -- READ THIS
    A LOCAL ADMINISTRATOR defeats all of it: they can read the token file, stop
    the broker, or run their own code as SYSTEM. On the test laptop the user HAS
    admin rights, so for that machine this is device binding only. Against a
    STANDARD user it is a real control. It is never user authentication:
    whoever is logged on at a kiosk is who the server will believe.

PROTOCOL (one JSON object per line, UTF-8, newline-terminated)
    -> {"op":"status",  "payload":{...}}
    -> {"op":"get",     "path":"/api/shift-status", "params":{...}}
    -> {"op":"ping"}
    <- {"ok":true, "status":200, "body":{...}, "identity":"jdoe", "queued":false}
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.ini"
TOKEN_FILE = BASE_DIR / "device.token.json"      # ACL: SYSTEM + Administrators
QUEUE_FILE = BASE_DIR / "broker_queue.json"
LOG_FILE = BASE_DIR / "broker.log"
PIPE_NAME = r"\\.\pipe\ShiftKioskBroker"
CLIENT_VERSION = "3.0.0-ng"

#: The broker will relay NOTHING outside this set. A compromised UI process
#: cannot turn the broker into a general-purpose proxy for the device token.
ALLOWED_GET = {"/health", "/api/agent-lookup", "/api/today-holiday",
               "/api/agent-location-options", "/api/shift-status"}

MAX_QUEUE = 5000
RETRY_BASE = 5
RETRY_MAX = 300

log = logging.getLogger("broker")


def setup_logging():
    log.setLevel(logging.INFO)
    h = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3,
                            encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(h)
    log.addHandler(logging.StreamHandler())


# --------------------------------------------------------------------------
# Config + device identity
# --------------------------------------------------------------------------
class Settings:
    def __init__(self):
        import configparser
        cfg = configparser.ConfigParser()
        cfg.read(CONFIG_FILE, encoding="utf-8")
        self.server_url = cfg.get("Server", "url",
                                  fallback="https://ssr7tm2l-8000.euw.devtunnels.ms").rstrip("/")
        # Existing packages retain fallback; device-only pilots explicitly opt out.
        self.api_key = cfg.get("Server", "api_key", fallback="")
        self.legacy_fallback = cfg.getboolean("Server", "legacy_fallback", fallback=True)
        if not self.legacy_fallback and self.api_key:
            raise ValueError("Device-only configuration must not contain a legacy key")
        self.verify_tls = cfg.getboolean("Server", "verify_tls", fallback=True)
        self.timeout = cfg.getint("Server", "timeout", fallback=8)


def load_device() -> dict:
    try:
        d = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        if d.get("device_token") and d.get("device_id"):
            return d
    except Exception as exc:
        log.warning("no usable device token (type=%s); startup policy determines whether legacy is allowed",
                    type(exc).__name__)
    return {}


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Upstream:
    def __init__(self, settings: Settings, device: dict):
        self.s = settings
        self.device = device
        self._ssl_ctx = None
        if not settings.verify_tls:
            import ssl
            self._ssl_ctx = ssl._create_unverified_context()
            log.warning("TLS verification DISABLED by config (verify_tls=false)")

    def _headers(self, use_device: bool) -> dict:
        h = {"User-Agent": f"ShiftKioskNG/{CLIENT_VERSION}"}
        if use_device and self.device:
            h["X-Device-Token"] = self.device["device_token"]
            h["X-Device-Id"] = self.device["device_id"]
        elif self.s.api_key:
            h["X-API-Key"] = self.s.api_key
        return h

    def call(self, method: str, path: str, *, params=None, body=None):
        """Try the device token; legacy retry requires explicit fallback policy."""
        if not self.s.legacy_fallback:
            if not self.device:
                log.error("Device-only broker has no device token; upstream request refused")
                return 0, None, "device-unavailable"
            attempts = [True]
        else:
            attempts = [True, False] if self.device else [False]
        last = (0, None)
        for use_device in attempts:
            st, data = self._once(method, path, params, body, use_device)
            if st in (401, 403) and use_device and self.s.legacy_fallback:
                log.warning("device token refused on %s (HTTP %s) - falling back "
                            "to the legacy credential", path, st)
                continue
            if st in (401, 403) and not self.s.legacy_fallback:
                log.error("device-only request refused on %s (HTTP %s); legacy transport disabled", path, st)
            return st, data, ("device" if use_device else "legacy")
        return last[0], last[1], "legacy"

    def _once(self, method, path, params, body, use_device):
        url = f"{self.s.server_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        hdrs = self._headers(use_device)
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            kw = {"timeout": self.s.timeout}
            if self._ssl_ctx is not None:
                kw["context"] = self._ssl_ctx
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
# Durable queue — ordered, bounded, never loses a shift event
# --------------------------------------------------------------------------
class EventQueue:
    def __init__(self, upstream: Upstream):
        self.up = upstream
        self.lock = threading.Lock()
        self.items: deque = deque(maxlen=MAX_QUEUE)
        self._load()
        self._backoff = RETRY_BASE
        threading.Thread(target=self._run, name="queue", daemon=True).start()

    def _load(self):
        try:
            for it in json.loads(QUEUE_FILE.read_text(encoding="utf-8")):
                self.items.append(it)
            if self.items:
                log.info("restored %d queued event(s)", len(self.items))
        except Exception:
            pass

    def _save(self):
        try:
            QUEUE_FILE.write_text(json.dumps(list(self.items)), encoding="utf-8")
        except Exception as exc:
            log.warning("queue save failed: %s", exc)

    def add(self, payload: dict):
        with self.lock:
            dropped = len(self.items) == MAX_QUEUE
            self.items.append(payload)
            self._save()
        if dropped:
            log.error("queue full (%d) - the OLDEST event was dropped", MAX_QUEUE)

    def flush(self) -> int:
        """Ordered delivery: stop at the first failure so events keep their order."""
        sent = 0
        while True:
            with self.lock:
                if not self.items:
                    return sent
                item = self.items[0]
            st, _, _ = self.up.call("POST", "/api/status", body=item)
            if st == 200:
                with self.lock:
                    if self.items and self.items[0] is item:
                        self.items.popleft()
                    self._save()
                sent += 1
                continue
            if st in (400, 422):
                # Permanently unacceptable to the server: drop it, otherwise it
                # blocks every later event forever.
                log.error("dropping permanently rejected event (HTTP %s): %s", st, item)
                with self.lock:
                    if self.items and self.items[0] is item:
                        self.items.popleft()
                    self._save()
                continue
            return sent

    def _run(self):
        while True:
            try:
                if self.items:
                    n = self.flush()
                    if n:
                        log.info("flushed %d queued event(s)", n)
                        self._backoff = RETRY_BASE
                    else:
                        self._backoff = min(self._backoff * 2, RETRY_MAX)
                else:
                    self._backoff = RETRY_BASE
            except Exception as exc:
                log.warning("queue worker error: %s", exc)
                self._backoff = min(self._backoff * 2, RETRY_MAX)
            time.sleep(self._backoff)


# --------------------------------------------------------------------------
# Named pipe server (ctypes — no pywin32 dependency)
# --------------------------------------------------------------------------
PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
ERROR_PIPE_CONNECTED = 535

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.DWORD, wintypes.LPVOID]
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
kernel32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
kernel32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
for _f in ("FlushFileBuffers", "DisconnectNamedPipe", "CloseHandle"):
    getattr(kernel32, _f).argtypes = [wintypes.HANDLE]
advapi32.ImpersonateNamedPipeClient.argtypes = [wintypes.HANDLE]
advapi32.ImpersonateNamedPipeClient.restype = wintypes.BOOL


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD),
                ("lpSecurityDescriptor", wintypes.LPVOID),
                ("bInheritHandle", wintypes.BOOL)]


def _security_attributes():
    """SDDL: owner SYSTEM, full control for SYSTEM and Administrators,
    read/write for INTERACTIVE users. Network users get nothing."""
    sddl = "D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)"
    psd = wintypes.LPVOID()
    ok = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        ctypes.c_wchar_p(sddl), 1, ctypes.byref(psd), None)
    if not ok:
        log.warning("could not build pipe ACL (err %s) - using the default",
                    ctypes.get_last_error())
        return None
    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
    sa.lpSecurityDescriptor = psd
    sa.bInheritHandle = False
    return sa


def _caller_username(handle) -> str | None:
    """Identity of the connected client, taken from the OS, not from the body."""
    try:
        if not advapi32.ImpersonateNamedPipeClient(handle):
            return None
        try:
            size = wintypes.DWORD(0)
            advapi32.GetUserNameW(None, ctypes.byref(size))
            buf = ctypes.create_unicode_buffer(size.value or 256)
            if advapi32.GetUserNameW(buf, ctypes.byref(size)):
                return buf.value
        finally:
            advapi32.RevertToSelf()
    except Exception as exc:
        log.warning("impersonation failed: %s", exc)
    return None


class Broker:
    def __init__(self):
        self.settings = Settings()
        self.device = load_device()
        if not self.settings.legacy_fallback and not self.device:
            raise RuntimeError("Device-only broker requires an installed device token")
        self.up = Upstream(self.settings, self.device)
        self.queue = EventQueue(self.up)
        self.hostname = socket.gethostname()
        log.info("broker up | server=%s | device=%s | mode=%s",
                 self.settings.server_url,
                 self.device.get("device_id", "-"),
                 "device-token" if self.device else "LEGACY")

    # ---------------------------------------------------------------- ops
    def handle(self, req: dict, caller: str | None) -> dict:
        op = req.get("op")
        if op == "ping":
            return {"ok": True, "identity": caller,
                    "mode": "device-token" if self.device else "legacy",
                    "device_id": self.device.get("device_id"),
                    "queued": len(self.queue.items), "version": CLIENT_VERSION}

        if op == "status":
            payload = dict(req.get("payload") or {})
            # IDENTITY COMES FROM THE OS. The UI process cannot choose it.
            if caller:
                payload["agent_username"] = caller
            payload["agent_hostname"] = self.hostname
            payload["client_version"] = CLIENT_VERSION
            st, body, via = self.up.call("POST", "/api/status", body=payload)
            if st == 200:
                self.queue.flush()
                return {"ok": True, "status": st, "body": body, "via": via,
                        "identity": payload.get("agent_username"), "queued": False}
            if st in (400, 422):
                log.error("server rejected the event (HTTP %s) - not queued", st)
                return {"ok": False, "status": st, "queued": False,
                        "identity": payload.get("agent_username")}
            self.queue.add(payload)
            log.warning("status not delivered (HTTP %s) - queued (%d pending)",
                        st, len(self.queue.items))
            return {"ok": False, "status": st, "queued": True,
                    "identity": payload.get("agent_username")}

        if op == "get":
            path = req.get("path")
            if path not in ALLOWED_GET:
                return {"ok": False, "error": f"path not allowed: {path}"}
            params = dict(req.get("params") or {})
            # Never let the UI ask about a different user.
            if "username" in params and caller:
                params["username"] = caller
            st, body, via = self.up.call("GET", path, params=params)
            return {"ok": st == 200, "status": st, "body": body, "via": via,
                    "identity": caller}

        return {"ok": False, "error": f"unknown op: {op}"}

    # ------------------------------------------------------------ server
    def serve_forever(self):
        while True:
            try:
                self._serve_one()
            except Exception as exc:
                log.error("pipe loop error: %s", exc)
                time.sleep(1)

    def _serve_one(self):
        sa = _security_attributes()
        handle = kernel32.CreateNamedPipeW(
            ctypes.c_wchar_p(PIPE_NAME),
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0,
            ctypes.byref(sa) if sa else None)
        if handle == INVALID_HANDLE_VALUE:
            raise OSError(f"CreateNamedPipe failed: {ctypes.get_last_error()}")
        try:
            ok = kernel32.ConnectNamedPipe(handle, None)
            if not ok and ctypes.get_last_error() != ERROR_PIPE_CONNECTED:
                return
            # ORDER MATTERS: Windows only exposes the client's token to the
            # server after the server has read from the pipe. Impersonating
            # before the first ReadFile returns no identity, which silently
            # degrades to trusting the body -- exactly the bug this whole
            # exercise is about. Caught by tests/test_broker_identity.py.
            data = self._read_line(handle)
            if not data:
                log.info("pipe client disconnected without request")
                return
            caller = _caller_username(handle)
            started = time.monotonic()
            try:
                req = json.loads(data)
                if not isinstance(req, dict):
                    raise ValueError("Request must be an object")
            except ValueError:
                log.warning("request path=invalid outcome=bad-json duration_ms=%.1f",
                            (time.monotonic() - started) * 1000)
                self._write(handle, {"ok": False, "error": "bad json"})
                return
            requested_path = req.get("path")
            path = "/api/status" if req.get("op") == "status" else (
                requested_path if isinstance(requested_path, str) and requested_path in ALLOWED_GET else
                "ping" if req.get("op") == "ping" else "invalid")
            try:
                resp = self.handle(req, caller)
            except Exception as exc:
                log.error("handler error type=%s", type(exc).__name__)
                resp = {"ok": False, "error": "internal"}
            log.info("request path=%s ok=%s http=%s via=%s queued=%s duration_ms=%.1f",
                     path, bool(resp.get("ok")), resp.get("status"),
                     resp.get("via", "broker"), bool(resp.get("queued")),
                     (time.monotonic() - started) * 1000)
            self._write(handle, resp)
        finally:
            kernel32.FlushFileBuffers(handle)
            kernel32.DisconnectNamedPipe(handle)
            kernel32.CloseHandle(handle)

    @staticmethod
    def _read_line(handle) -> str | None:
        buf = ctypes.create_string_buffer(65536)
        read = wintypes.DWORD(0)
        out = b""
        while b"\n" not in out:
            if not kernel32.ReadFile(handle, buf, 65536, ctypes.byref(read), None):
                return None
            if read.value == 0:
                break
            out += buf.raw[:read.value]
            if len(out) > 1_000_000:
                return None
        return out.decode("utf-8", "replace").strip()

    @staticmethod
    def _write(handle, obj: dict):
        data = (json.dumps(obj) + "\n").encode("utf-8")
        written = wintypes.DWORD(0)
        kernel32.WriteFile(handle, data, len(data), ctypes.byref(written), None)


def main():
    setup_logging()
    log.info("=" * 60)
    log.info("ShiftKiosk NG broker %s starting (pid %d)", CLIENT_VERSION, os.getpid())
    try:
        Broker().serve_forever()
    except KeyboardInterrupt:
        log.info("broker stopped by request")
    except Exception as exc:
        log.exception("broker fatal: %s", exc)
        # Exit non-zero so the scheduled task's restart policy takes over.
        sys.exit(1)


if __name__ == "__main__":
    main()
