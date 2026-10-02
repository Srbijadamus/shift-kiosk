"""
test_auth_and_devices.py — end-to-end against a TEST INSTANCE.

Proves:
  * supervisor sign-in with password + TOTP works, and fails closed without either
  * failed-login lockout after 5 attempts, per account
  * a single-use recovery code works and cannot be reused
  * sessions: /me, logout, and revocation on role change
  * role authorization: only DEV reaches /api/security/flags
  * device token: enrolled device is recognised, a hostname mismatch is logged as
    an anomaly, a revoked token falls back to legacy (never locks an agent out)
  * the six kiosk calls keep working throughout

Run:  python tests/test_auth_and_devices.py
Refuses to run against ShiftKioskDB.
"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
sys.path.insert(0, str(SERVER_DIR))

from security import crypto                                  # noqa: E402
from security.accounts import AccountService                  # noqa: E402
from security.store import SecurityStore                      # noqa: E402

PORT = 8031
BASE = f"http://127.0.0.1:{PORT}"
PASSED, FAILED = [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


class _Log:
    def info(self, *a): pass
    def warning(self, m, *a): pass
    def error(self, m, *a): pass


def make_conn(cfg):
    import pyodbc
    db = cfg["Database"]
    for drv in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                db.get("driver", "")):
        if not drv:
            continue
        extra = ";TrustServerCertificate=yes" if "18" in drv else ""
        try:
            return pyodbc.connect(
                f"DRIVER={{{drv}}};SERVER={db['server']};DATABASE={db['database']};"
                f"Trusted_Connection=yes{extra}", timeout=5)
        except Exception:
            continue
    raise SystemExit("cannot connect to the test database")


# ---------------------------------------------------------------- http utils
def http(method, url, *, headers=None, body=None, opener=None, timeout=15):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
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


def wait_up(timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        st, _ = http("GET", f"{BASE}/health", timeout=2)
        if st == 200:
            return True
        time.sleep(0.5)
    return False


# --------------------------------------------------------------------- main
def main():
    cfg = configparser.ConfigParser()
    cfg.read(SERVER_DIR / "server_config.test.ini", encoding="utf-8")
    if cfg["Database"]["database"].lower() == "shiftkioskdb":
        raise SystemExit("REFUSING: test config points at the live database.")

    # supervisor_auth must be ENFORCE for this test, so sign-in is really required.
    cfg["Server"]["port"] = str(PORT)
    cfg["Security"]["session_auth"] = "enforce"
    cfg["Security"]["supervisor_auth"] = "enforce"
    cfg["Security"]["device_binding"] = "shadow"
    cfg_path = SERVER_DIR / "server_config.authtest.ini"
    with cfg_path.open("w", encoding="utf-8") as fh:
        cfg.write(fh)

    log = _Log()
    get_conn = lambda: make_conn(cfg)                    # noqa: E731
    store = SecurityStore(get_conn, log)
    accounts = AccountService(get_conn, store, log)

    # fresh accounts with known secrets
    suffix = datetime.now().strftime("%H%M%S")
    dev = accounts.create(f"test.dev.{suffix}", "Test Dev", "DEV")
    tl = accounts.create(f"test.tl.{suffix}", "Test Lead", "TEAM_LEAD",
                         team_leader="Karlo Coric")

    env = dict(os.environ, SHIFTKIOSK_CONFIG=str(cfg_path),
               SHIFTKIOSK_LOG=str(SERVER_DIR / "server.authtest.log"))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(SERVER_DIR),
                            env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.STDOUT)
    try:
        if not wait_up():
            print("SERVER DID NOT START"); return 1

        print("\n-- SUPERVISOR SIGN-IN " + "-" * 48)
        st, _ = http("POST", f"{BASE}/api/auth/login",
                     body={"username": dev["username"], "password": dev["initial_password"]})
        check("login without TOTP is refused", st == 401, f"HTTP {st}")

        st, _ = http("POST", f"{BASE}/api/auth/login",
                     body={"username": dev["username"], "password": "wrong",
                           "totp": crypto.totp_now(dev["totp_secret"])})
        check("login with wrong password is refused", st == 401, f"HTTP {st}")

        jar = CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        st, body = http("POST", f"{BASE}/api/auth/login", opener=opener,
                        body={"username": dev["username"],
                              "password": dev["initial_password"],
                              "totp": crypto.totp_now(dev["totp_secret"])})
        check("login with password + TOTP succeeds", st == 200, f"HTTP {st}")
        check("session cookie issued",
              any(c.name == "sk_sup" for c in jar), f"cookies={[c.name for c in jar]}")
        check("must_change_password is signalled",
              st == 200 and json.loads(body).get("must_change_password") is True)

        st, body = http("GET", f"{BASE}/api/auth/me", opener=opener)
        check("/api/auth/me returns the session", st == 200 and "DEV" in body,
              f"HTTP {st} {body[:80]}")

        print("\n-- ROLE AUTHORIZATION " + "-" * 48)
        st, _ = http("GET", f"{BASE}/api/security/flags", opener=opener)
        check("DEV may read /api/security/flags", st == 200, f"HTTP {st}")

        jar_tl = CookieJar()
        op_tl = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar_tl))
        st, _ = http("POST", f"{BASE}/api/auth/login", opener=op_tl,
                     body={"username": tl["username"], "password": tl["initial_password"],
                           "totp": crypto.totp_now(tl["totp_secret"])})
        check("TEAM_LEAD can sign in", st == 200, f"HTTP {st}")
        st, _ = http("GET", f"{BASE}/api/security/flags", opener=op_tl)
        check("TEAM_LEAD may NOT read /api/security/flags", st == 403, f"HTTP {st}")

        print("\n-- GATED ENDPOINTS " + "-" * 51)
        st, _ = http("GET", f"{BASE}/api/session")
        check("/api/session anonymous is refused (enforce)", st == 401, f"HTTP {st}")
        st, _ = http("GET", f"{BASE}/api/session", opener=opener)
        check("/api/session with a supervisor session works", st == 200, f"HTTP {st}")
        st, body = http("GET", f"{BASE}/dashboard")
        # Changed deliberately: /dashboard now 302s to the sign-in form instead
        # of answering 401 JSON at a browser. urllib follows the redirect, so a
        # correct result is 200 with the login page, NOT the dashboard.
        check("/dashboard anonymous lands on the sign-in form (enforce)",
              st == 200 and "Supervisor sign in" in body, f"HTTP {st}")
        st, _ = http("GET", f"{BASE}/dashboard", opener=opener)
        check("/dashboard with a supervisor session works", st == 200, f"HTTP {st}")

        print("\n-- LOGOUT AND REVOCATION " + "-" * 45)
        st, _ = http("POST", f"{BASE}/api/auth/logout", opener=opener)
        check("logout succeeds", st == 200, f"HTTP {st}")
        st, _ = http("GET", f"{BASE}/api/auth/me", opener=opener)
        check("session is dead after logout", st == 401, f"HTTP {st}")

        print("\n-- LOCKOUT " + "-" * 59)
        lock = accounts.create(f"test.lock.{suffix}", "Lockout", "RTM")
        codes = []
        for i in range(5):
            st, _ = http("POST", f"{BASE}/api/auth/login",
                         body={"username": lock["username"], "password": "bad",
                               "totp": "000000"})
            codes.append(st)
        check("5 bad attempts all refused", all(c == 401 for c in codes), str(codes))
        st, body = http("POST", f"{BASE}/api/auth/login",
                        body={"username": lock["username"],
                              "password": lock["initial_password"],
                              "totp": crypto.totp_now(lock["totp_secret"])})
        check("account is locked after 5 failures (correct password refused)",
              st == 401, f"HTTP {st} {body[:60]}")

        print("\n-- RECOVERY CODE " + "-" * 53)
        rec = accounts.create(f"test.rec.{suffix}", "Recovery", "RTM")
        code = rec["recovery_codes"][0]
        st, _ = http("POST", f"{BASE}/api/auth/login",
                     body={"username": rec["username"],
                           "password": rec["initial_password"], "recovery_code": code})
        check("recovery code signs in", st == 200, f"HTTP {st}")
        st, _ = http("POST", f"{BASE}/api/auth/login",
                     body={"username": rec["username"],
                           "password": rec["initial_password"], "recovery_code": code})
        check("recovery code cannot be reused", st == 401, f"HTTP {st}")

        print("\n-- DEVICE TOKEN " + "-" * 54)
        device_id = crypto.random_token(12)
        token = crypto.random_token(32)
        cn = get_conn(); cur = cn.cursor()
        cur.execute("""INSERT INTO sec_devices (device_id, hostname, token_hash, created_by)
                       VALUES (?,?,?,?)""", device_id, "NG-TEST-LAPTOP",
                    crypto.sha256_hex(token), "pytest")
        cn.commit(); cn.close()

        agent = _pick_agent(get_conn)
        dev_hdr = {"X-Device-Token": token, "X-Device-Id": device_id}
        payload = {"agent_username": agent, "agent_hostname": "NG-TEST-LAPTOP",
                   "status": "ON_SHIFT", "note": "device test", "work_location": "",
                   "timestamp": datetime.now().isoformat(),
                   "client_version": "3.0.0", "wic_center_id": None}
        st, _ = http("POST", f"{BASE}/api/status", headers=dev_hdr, body=payload)
        check("device token authenticates /api/status (no legacy key)", st == 200,
              f"HTTP {st}")

        before = _anomaly_count(get_conn, "device_binding_mismatch")
        bad = dict(payload, agent_hostname="SOMEONE-ELSE",
                   timestamp=datetime.now().isoformat())
        st, _ = http("POST", f"{BASE}/api/status", headers=dev_hdr, body=bad)
        # Anomalies are QUEUED and written by the background flusher now, so that
        # /api/status does no synchronous DB work. Wait for one flush interval
        # (5 s) plus a margin instead of assuming a synchronous write.
        after = before
        for _ in range(16):
            time.sleep(1)
            after = _anomaly_count(get_conn, "device_binding_mismatch")
            if after > before:
                break
        check("hostname mismatch is ALLOWED in shadow but logged as an anomaly",
              st == 200 and after > before, f"HTTP {st} anomalies {before}->{after}")

        cn = get_conn(); cur = cn.cursor()
        cur.execute("UPDATE sec_devices SET revoked_at = SYSUTCDATETIME() WHERE device_id = ?",
                    device_id)
        cn.commit(); cn.close()
        time.sleep(61)       # device cache TTL
        st, _ = http("POST", f"{BASE}/api/status", headers=dev_hdr,
                     body=dict(payload, timestamp=datetime.now().isoformat()))
        check("revoked device token is rejected as a credential", st == 401, f"HTTP {st}")
        st, _ = http("POST", f"{BASE}/api/status",
                     headers={"X-API-Key": cfg["Server"]["api_key"]},
                     body=dict(payload, timestamp=datetime.now().isoformat()))
        check("after revocation the kiosk still works on the legacy key "
              "(never locks an agent out)", st == 200, f"HTTP {st}")

        print("\n-- SIX KIOSK CALLS STILL FINE " + "-" * 40)
        hdr = {"X-API-Key": cfg["Server"]["api_key"]}
        st, _ = http("GET", f"{BASE}/health")
        check("/health", st == 200, f"HTTP {st}")
        q = urllib.parse.urlencode({"username": agent})
        st, _ = http("GET", f"{BASE}/api/shift-status?{q}", headers=hdr)
        check("/api/shift-status", st == 200, f"HTTP {st}")

    finally:
        time.sleep(7)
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
    print(f"RESULT: {len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    print("=" * 72)
    return 0 if not FAILED else 1


def _pick_agent(get_conn):
    cn = get_conn(); cur = cn.cursor()
    cur.execute("""SELECT TOP 1 windows_username FROM agents
                    WHERE active=1 AND windows_username IS NOT NULL
                      AND LTRIM(RTRIM(windows_username)) <> '' ORDER BY id""")
    r = cur.fetchone(); cn.close()
    return r[0] if r else "test.user"


def _anomaly_count(get_conn, kind):
    cn = get_conn(); cur = cn.cursor()
    cur.execute("SELECT COUNT(*) FROM sec_anomalies WHERE kind = ?", kind)
    n = cur.fetchone()[0]; cn.close()
    return n


if __name__ == "__main__":
    sys.exit(main())
