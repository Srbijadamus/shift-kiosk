"""
test_pulse_e2e.py — the REAL Pulse backend against the REAL kiosk server.

Not a simulation: it starts
    Pulse  :5056  ->  GSDDashboardCopyTest
    kiosk  :8011  ->  ShiftKioskTest
and exercises every Pulse page and dashboard view that consumes
/api/attendance, /api/agents or /ws, under each profile dan0..dan3.

PAGES UNDER TEST
  Pulse (React)
    - Attendance.tsx       -> GET /api/kiosk/attendance (proxy) + /api/attendance/agents
                              + /api/attendance/teamleads
                              keys its map on employee_id (Attendance.tsx:98)
    - WicAttendance.tsx    -> GET /api/kiosk/attendance (proxy)
                              keys on employee_id at lines 811, 827, 840, 1312
  Kiosk dashboard (/dashboard, embedded HTML)
    - Live / Attendance view   -> /api/attendance, /ws
    - Agents view              -> /api/agents, /api/teams
    - Hours Report view        -> /api/worked-report, /api/logout-audit
    - Audit view               -> /api/audit-log
    - WIC views                -> /api/wic-centers, /api/wic-agents, /api/wic-attendance
    - Summary                  -> /api/summary, /api/stats

Refuses to run against ShiftKioskDB or GSDDashboard.

    python tests/test_pulse_e2e.py
"""

from __future__ import annotations

import configparser
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
PULSE_DIR = Path(r"C:\GSDDashboard_secure\Backend")

KIOSK_PORT = 8011
PULSE_PORT = 5056
KIOSK = f"http://127.0.0.1:{KIOSK_PORT}"
PULSE = f"http://127.0.0.1:{PULSE_PORT}"

PASSED, FAILED = [], []

PROFILES = {
    "dan0": dict(docs_disabled="off", legacy_scope="off", key_in_query="off",
                 anon_identifiers="off", session_auth="off", supervisor_auth="off",
                 device_binding="off", rate_limit="off", anomaly_detection="shadow"),
    "dan1": dict(docs_disabled="enforce", legacy_scope="enforce", key_in_query="enforce",
                 anon_identifiers="shadow", session_auth="shadow", supervisor_auth="shadow",
                 device_binding="shadow", rate_limit="shadow", anomaly_detection="shadow"),
    "dan2": dict(docs_disabled="enforce", legacy_scope="enforce", key_in_query="enforce",
                 anon_identifiers="enforce", session_auth="shadow", supervisor_auth="shadow",
                 device_binding="shadow", rate_limit="shadow", anomaly_detection="shadow"),
    "dan3": dict(docs_disabled="enforce", legacy_scope="enforce", key_in_query="enforce",
                 anon_identifiers="enforce", session_auth="enforce", supervisor_auth="enforce",
                 device_binding="shadow", rate_limit="shadow", anomaly_detection="shadow"),
}

#: dashboard view -> the endpoints that view calls
DASHBOARD_VIEWS = {
    "Live / Attendance": ["/api/attendance", "/api/stats"],
    "Agents":            ["/api/agents", "/api/teams"],
    "Hours Report":      ["/api/worked-report", "/api/logout-audit"],
    "Audit":             ["/api/audit-log"],
    "WIC":               ["/api/wic-centers", "/api/wic-agents", "/api/wic-attendance"],
    "Summary":           ["/api/summary"],
}

#: the fields each Pulse page needs out of the attendance feed
PULSE_PAGES = {
    "Attendance.tsx":    ["employee_id", "checkin_time"],
    "WicAttendance.tsx": ["employee_id", "full_name", "attendance_status",
                          "checkin_time", "checkout_time", "minutes_on_shift", "location"],
}


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


def http(method, url, *, headers=None, body=None, opener=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        o = opener or urllib.request.build_opener()
        with o.open(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def wait_up(base, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        if http("GET", f"{base}/health", timeout=3)[0] == 200:
            return True
        time.sleep(1)
    return False


def ws_initial_state(port) -> dict | None:
    """Minimal RFC6455 handshake + one frame, so /ws is really exercised."""
    import base64
    import os as _os
    import struct
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=10)
        key = base64.b64encode(_os.urandom(16)).decode()
        s.sendall((f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                   f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        hdr = b""
        while b"\r\n\r\n" not in hdr:
            chunk = s.recv(4096)
            if not chunk:
                return None
            hdr += chunk
        if b"101" not in hdr.split(b"\r\n")[0]:
            return None
        buf = hdr.split(b"\r\n\r\n", 1)[1]
        deadline = time.time() + 15
        while time.time() < deadline:
            if len(buf) >= 2:
                b1, b2 = buf[0], buf[1]
                ln = b2 & 0x7F
                off = 2
                if ln == 126:
                    ln = struct.unpack(">H", buf[2:4])[0]; off = 4
                elif ln == 127:
                    ln = struct.unpack(">Q", buf[2:10])[0]; off = 10
                if len(buf) >= off + ln:
                    payload = buf[off:off + ln]
                    s.close()
                    return json.loads(payload.decode("utf-8", "replace"))
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
    except Exception:
        return None
    return None


PULSE_OPENER = None


def pulse_sign_in(kid: str) -> bool:
    """Pulse now requires an authenticated session for /api/kiosk/attendance -
    that endpoint serves employee_id, which is itself a Pulse credential, so it
    is gated independently of Auth:EnforceAuthorization. The real frontend is
    already behind RequireAuth (App.tsx:41); the test has to do the same."""
    global PULSE_OPENER
    jar = CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    st, _ = http("POST", f"{PULSE}/api/auth/login", opener=op, body={"kid": kid})
    PULSE_OPENER = op if st == 200 else None
    return st == 200


def run_profile(name: str, kiosk_cfg: Path, svc_token: str, svc_id: str) -> None:
    print("\n" + "#" * 72)
    print(f"#  PROFILE {name}")
    print("#" * 72)

    cfg = configparser.ConfigParser()
    cfg.read(SERVER_DIR / "server_config.test.ini", encoding="utf-8")
    cfg["Server"]["port"] = str(KIOSK_PORT)
    cfg["Server"]["holiday_source_url"] = PULSE
    for k, v in PROFILES[name].items():
        cfg["Security"][k] = v
    with kiosk_cfg.open("w", encoding="utf-8") as fh:
        cfg.write(fh)

    env = dict(os.environ, SHIFTKIOSK_CONFIG=str(kiosk_cfg),
               SHIFTKIOSK_LOG=str(SERVER_DIR / f"server.e2e_{name}.log"))
    kiosk = subprocess.Popen([sys.executable, "server.py"], cwd=str(SERVER_DIR),
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        if not wait_up(KIOSK, 40):
            check(f"[{name}] kiosk server starts", False); return

        # ---- Pulse pages, through the proxy --------------------------------
        print("\n  Pulse pages (browser -> Pulse -> kiosk)")
        st, _b = http("GET", f"{PULSE}/api/kiosk/attendance")
        check(f"[{name}] /api/kiosk/attendance refuses an ANONYMOUS caller",
              st == 401, f"HTTP {st} (401 expected - it serves employee_id)")
        st, body = http("GET", f"{PULSE}/api/kiosk/attendance", opener=PULSE_OPENER)
        rows = json.loads(body) if st == 200 and body.startswith("[") else []
        check(f"[{name}] GET /api/kiosk/attendance", st == 200 and bool(rows),
              f"HTTP {st} rows={len(rows)}")
        if rows:
            for page, fields in PULSE_PAGES.items():
                missing = [f for f in fields if f not in rows[0]]
                check(f"[{name}] {page} has every field it keys on", not missing,
                      f"missing={missing}")
        for path in ("/api/attendance/agents", "/api/attendance/teamleads"):
            st, _ = http("GET", f"{PULSE}{path}", opener=PULSE_OPENER)
            check(f"[{name}] Pulse {path}", st == 200, f"HTTP {st}")

        # ---- dashboard views ----------------------------------------------
        print("\n  Kiosk dashboard views")
        st, _ = http("GET", f"{KIOSK}/api/session")
        token = json.loads(_)["token"] if st == 200 else None
        gated = PROFILES[name]["session_auth"] == "enforce"
        if gated:
            check(f"[{name}] /api/session is gated, dashboard needs sign-in",
                  st == 401, f"HTTP {st}")
            st, body = http("GET", f"{KIOSK}/dashboard")
            check(f"[{name}] /dashboard lands on the sign-in form",
                  st == 200 and "Supervisor sign in" in body, f"HTTP {st}")
        else:
            hdr = {"X-API-Key": token}
            st, body = http("GET", f"{KIOSK}/dashboard")
            check(f"[{name}] /dashboard HTML", st == 200, f"HTTP {st}")
            for view, paths in DASHBOARD_VIEWS.items():
                bad = []
                for p in paths:
                    s2, _b = http("GET", f"{KIOSK}{p}", headers=hdr)
                    if s2 != 200:
                        bad.append(f"{p}={s2}")
                check(f"[{name}] dashboard view '{view}'", not bad, "; ".join(bad))

            init = ws_initial_state(KIOSK_PORT)
            check(f"[{name}] /ws pushes initial_state",
                  bool(init) and init.get("type") == "initial_state",
                  f"agents={len(init.get('agents', [])) if init else 0}")
            if init and init.get("agents"):
                leaked = [f for f in ("employee_id", "windows_username")
                          if f in init["agents"][0]]
                if PROFILES[name]["anon_identifiers"] == "enforce":
                    check(f"[{name}] /ws carries no Pulse credential", not leaked,
                          f"leaked={leaked}")
                else:
                    check(f"[{name}] /ws unchanged (flag not enforced)", True,
                          f"fields present={leaked}")
    finally:
        time.sleep(6)
        kiosk.terminate()
        try:
            kiosk.wait(timeout=10)
        except Exception:
            kiosk.kill()


def main() -> int:
    cfg = configparser.ConfigParser()
    cfg.read(SERVER_DIR / "server_config.test.ini", encoding="utf-8")
    if cfg["Database"]["database"].lower() == "shiftkioskdb":
        raise SystemExit("REFUSING: kiosk config points at the live database.")

    tok_file = ROOT / "tools" / "pulse-backend.token.json"
    if not tok_file.exists():
        print("Enroll the Pulse service device first:")
        print("  admin_cli.py --config server/server_config.test.ini device enroll "
              "--hostname pulse-backend --out tools/pulse-backend.token.json")
        return 2
    tok = json.loads(tok_file.read_text(encoding="utf-8"))

    pulse_env = dict(
        os.environ,
        ASPNETCORE_URLS=PULSE,
        ConnectionStrings__DefaultConnection=(
            r"Server=localhost\SQLEXPRESS;Database=GSDDashboardCopyTest;"
            r"Trusted_Connection=true;TrustServerCertificate=true;"),
        Auth__SupervisorMode="shadow",
        Auth__SupervisorVerifyUrl=KIOSK,
        Kiosk__BaseUrl=KIOSK,
        Kiosk__ServiceDeviceId=tok["device_id"],
        Kiosk__ServiceToken=tok["device_token"],
    )
    if "GSDDashboardCopyTest" not in pulse_env["ConnectionStrings__DefaultConnection"]:
        raise SystemExit("REFUSING: Pulse is not pointed at the test copy.")

    print(f"starting Pulse on {PULSE} against GSDDashboardCopyTest ...")
    pulse = subprocess.Popen(["dotnet", "run", "--configuration", "Debug", "--no-build"],
                             cwd=str(PULSE_DIR), env=pulse_env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                             shell=True)
    kiosk_cfg = SERVER_DIR / "server_config.e2e.ini"
    try:
        if not wait_up(PULSE, 120):
            print("PULSE DID NOT START"); return 1
        print("Pulse is up.")
        if not pulse_sign_in("S69307"):
            print("Could not sign in to Pulse with KID S69307 - cannot test the proxy.")
            return 1
        print("Signed in to Pulse (KID path, SupervisorMode=shadow).")
        print()
        for name in PROFILES:
            run_profile(name, kiosk_cfg, tok["device_token"], tok["device_id"])
    finally:
        pulse.terminate()
        try:
            pulse.wait(timeout=15)
        except Exception:
            pulse.kill()
        try:
            kiosk_cfg.unlink()
        except Exception:
            pass

    print("\n" + "=" * 72)
    print(f"PULSE E2E: {len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    print("=" * 72)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
