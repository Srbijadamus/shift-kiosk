"""
test_consumers.py — proves the OTHER consumers keep working, not just kiosks.

The replay harness only ever spoke as an old kiosk with the legacy key. That
blind spot hid two real breakages, both found by writing this file:

  1. The supervisor dashboard at /dashboard authenticates its ~25 XHR calls with
     a SESSION TOKEN from /api/session (server.py:2791, 3595, 3621 set
     HEADERS['X-API-Key']=SESSION_TOKEN). The first version of the legacy_scope
     rule scoped CRED_SESSION_TOKEN to the six kiosk paths too, so every
     dashboard call returned 403.

  2. The Pulse React pages Attendance.tsx and WicAttendance.tsx fetch the kiosk
     /api/attendance anonymously and key their maps on `employee_id`
     (Attendance.tsx:98, WicAttendance.tsx:811/827/840/1312). anon_identifiers
     strips exactly that field, so both pages collapse.

Run against a TEST INSTANCE only. Refuses ShiftKioskDB.

    python tests/test_consumers.py --profile dan2
    python tests/test_consumers.py --profile dan3
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
PORT = 8041
BASE = f"http://127.0.0.1:{PORT}"

PASSED, FAILED = [], []

#: Every path the embedded dashboard calls with the session token, taken from
#: the DASHBOARD_HTML javascript in server.py. GET only - the writes are covered
#: by test_auth_and_devices.py.
DASHBOARD_GETS = [
    "/api/attendance", "/api/agents", "/api/teams", "/api/audit-log",
    "/api/summary", "/api/wic-centers", "/api/wic-agents", "/api/worked-report",
    "/api/logout-audit", "/api/stats",
]

#: Fields the Pulse React pages declare as REQUIRED on KioskRecord.
PULSE_REQUIRED = {
    "Attendance.tsx": ["employee_id", "checkin_time"],
    "WicAttendance.tsx": ["employee_id", "full_name", "attendance_status",
                          "checkin_time", "checkout_time", "minutes_on_shift",
                          "location"],
}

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


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


def http(method, url, *, headers=None, body=None, timeout=20):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def wait_up(timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if http("GET", f"{BASE}/health", timeout=2)[0] == 200:
            return True
        time.sleep(0.5)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="dan1", choices=list(PROFILES))
    args = ap.parse_args()

    cfg = configparser.ConfigParser()
    cfg.read(SERVER_DIR / "server_config.test.ini", encoding="utf-8")
    if cfg["Database"]["database"].lower() == "shiftkioskdb":
        raise SystemExit("REFUSING: test config points at the live database.")
    cfg["Server"]["port"] = str(PORT)
    if not cfg.has_section("Security"):
        cfg.add_section("Security")
    for k, v in PROFILES[args.profile].items():
        cfg["Security"][k] = v
    cfg_path = SERVER_DIR / "server_config.consumers.ini"
    with cfg_path.open("w", encoding="utf-8") as fh:
        cfg.write(fh)

    env = dict(os.environ, SHIFTKIOSK_CONFIG=str(cfg_path),
               SHIFTKIOSK_LOG=str(SERVER_DIR / "server.consumers.log"))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(SERVER_DIR),
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        if not wait_up():
            print("SERVER DID NOT START"); return 1
        print(f"\nprofile: {args.profile}  ({PROFILES[args.profile]})\n")

        session_enforced = PROFILES[args.profile]["session_auth"] == "enforce"

        # ---- consumer 0: there is a way back in --------------------------
        print("-- SIGN-IN PAGE (finding 5: enforce must not be a locked door) " + "-" * 8)
        st, body = http("GET", f"{BASE}/login")
        check("/login serves a sign-in form", st == 200 and "Supervisor sign in" in body,
              f"HTTP {st}")
        if session_enforced:
            # urllib follows redirects, so a 302 to /login lands on the form.
            st, body = http("GET", f"{BASE}/dashboard")
            check("/dashboard without a cookie lands on the sign-in form",
                  st == 200 and "Supervisor sign in" in body, f"HTTP {st}")
            st, _ = http("GET", f"{BASE}/api/session")
            check("/api/session without a cookie is refused", st == 401, f"HTTP {st}")

        # ---- consumer 1: the supervisor dashboard ------------------------
        print(chr(10) + "-- DASHBOARD (session token from /api/session) " + "-" * 25)
        st, body = http("GET", f"{BASE}/api/session")
        token = json.loads(body)["token"] if st == 200 else None
        if session_enforced:
            check("/api/session is gated (token only after sign-in)", token is None,
                  f"HTTP {st}")
        else:
            check("/api/session issues a token", st == 200 and bool(token), f"HTTP {st}")

        if token:
            hdr = {"X-API-Key": token}
            st, _ = http("GET", f"{BASE}/dashboard")
            check("/dashboard HTML loads", st == 200, f"HTTP {st}")
            bad = []
            for path in DASHBOARD_GETS:
                st, _ = http("GET", f"{BASE}{path}", headers=hdr)
                if st != 200:
                    bad.append(f"{path}={st}")
            check(f"all {len(DASHBOARD_GETS)} dashboard GETs work with the session token",
                  not bad, "; ".join(bad) if bad else "")

        # ---- consumer 2: the Pulse React pages ---------------------------
        print("\n-- PULSE FRONTEND (browser -> kiosk /api/attendance) " + "-" * 18)
        st, body = http("GET", f"{BASE}/api/attendance")
        rows = json.loads(body) if st == 200 and body.startswith("[") else []
        check("anonymous /api/attendance responds", st == 200 and bool(rows),
              f"HTTP {st} rows={len(rows)}")
        if rows:
            present = set(rows[0].keys())
            anon_enforced = PROFILES[args.profile]["anon_identifiers"] == "enforce"
            if anon_enforced:
                # dan3 contract: the anonymous feed MUST NOT carry a Pulse
                # credential any more. The old frontend is expected to stop
                # working here - that is why the proxy below exists and why the
                # dan3 profile has a hard precondition on the new build.
                leaked = [f for f in ("employee_id", "primary_kid", "secondary_kid",
                                      "infosys_email", "eon_email", "windows_username")
                          if f in present]
                check("anonymous feed carries NO Pulse credential (dan3 goal)",
                      not leaked, f"leaked={leaked}")
                check("the OLD frontend would break here - use the proxy build",
                      "employee_id" not in present,
                      "employee_id absent, as intended")
            else:
                for page, fields in PULSE_REQUIRED.items():
                    missing = [f for f in fields if f not in present]
                    check(f"{page}: old direct-fetch build still works",
                          not missing, f"missing={missing}")

        # ---- consumer 3: the Pulse BACKEND proxy -------------------------
        print("\n-- PULSE BACKEND PROXY (device token -> full payload) " + "-" * 17)
        dev = _service_device(cfg)
        if dev:
            st, body = http("GET", f"{BASE}/api/attendance",
                            headers={"X-Device-Token": dev})
            rows2 = json.loads(body) if st == 200 and body.startswith("[") else []
            check("proxy credential reaches /api/attendance", st == 200 and bool(rows2),
                  f"HTTP {st}")
            if rows2:
                # This is the path the NEW frontend uses via
                # Backend/Services/KioskProxyService.cs. It must keep every field
                # both Pulse pages declare, in every profile.
                need = sorted(set(PULSE_REQUIRED["WicAttendance.tsx"]) |
                              set(PULSE_REQUIRED["Attendance.tsx"]))
                missing = [f for f in need if f not in rows2[0]]
                check("proxy receives the FULL payload (all fields both pages need)",
                      not missing, f"missing={missing}")
        else:
            check("a pulse-backend service device is enrolled", False,
                  "run: admin_cli.py device enroll --hostname pulse-backend")

        # ---- THE TESTER'S ATTACK, replayed -------------------------------
        print(chr(10) + "-- ATTACK: anonymous token -> start a shift as someone else " + "-" * 11)
        scope_on = PROFILES[args.profile]["legacy_scope"] == "enforce"
        st, body = http("GET", f"{BASE}/api/session")
        atk_token = json.loads(body)["token"] if st == 200 else None
        if atk_token:
            victim = _pick_victim()
            payload = {"agent_username": victim, "agent_hostname": "ATTACKER-BOX",
                       "status": "ON_SHIFT", "note": "attack replay",
                       "work_location": "", "timestamp": datetime.now().isoformat(),
                       "client_version": "2.1.1", "wic_center_id": None}
            st, _ = http("POST", f"{BASE}/api/status",
                         headers={"X-API-Key": atk_token}, body=payload)
            if scope_on:
                check("ATTACK FAILS: session token cannot POST /api/status",
                      st == 403, f"HTTP {st} (403 expected)")
            else:
                check("attack still possible at this profile (expected, not yet closed)",
                      st == 200, f"HTTP {st}")
        else:
            check("ATTACK FAILS at the first step: /api/session is gated",
                  True, f"HTTP {st} - no token to attack with")

        # ---- consumer 4: the six kiosk calls, still ----------------------
        print("\n-- OLD KIOSK (legacy key) " + "-" * 45)
        khdr = {"X-API-Key": cfg["Server"]["api_key"]}
        for path in ("/health", "/api/today-holiday"):
            st, _ = http("GET", f"{BASE}{path}", headers=khdr if path != "/health" else None)
            check(f"{path}", st == 200, f"HTTP {st}")

    finally:
        time.sleep(6)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        try:
            cfg_path.unlink()
        except Exception:
            pass

    print("\n" + "=" * 72)
    print(f"PROFILE {args.profile}: {len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    print("=" * 72)
    return 0 if not FAILED else 1


def _pick_victim() -> str:
    """A real username, so the attack is realistic rather than a 404."""
    import configparser
    cfg = configparser.ConfigParser()
    cfg.read(SERVER_DIR / "server_config.test.ini", encoding="utf-8")
    try:
        import pyodbc
        db = cfg["Database"]
        cn = pyodbc.connect(
            f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={db['server']};"
            f"DATABASE={db['database']};Trusted_Connection=yes", timeout=5)
        cur = cn.cursor()
        cur.execute("""SELECT TOP 1 windows_username FROM agents
                        WHERE active=1 AND windows_username IS NOT NULL
                          AND LTRIM(RTRIM(windows_username)) <> '' ORDER BY id""")
        r = cur.fetchone(); cn.close()
        return r[0] if r else "victim.user"
    except Exception:
        return "victim.user"


def _service_device(cfg) -> str | None:
    """Reads the token the enrollment script stored for the Pulse backend."""
    f = ROOT / "tools" / "pulse-backend.token.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))["device_token"]
        except Exception:
            return None
    return None


if __name__ == "__main__":
    sys.exit(main())
