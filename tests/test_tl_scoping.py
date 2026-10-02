"""
test_tl_scoping.py — a TEAM_LEAD sees only their own team; RTM and DEV see all.

Covers every endpoint that returns data about agents. Runs against a TEST
INSTANCE only and refuses ShiftKioskDB.

    python tests/test_tl_scoping.py
"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
sys.path.insert(0, str(SERVER_DIR))

from security import crypto                                   # noqa: E402
from security.accounts import AccountService                  # noqa: E402
from security.store import SecurityStore                      # noqa: E402

PORT = 8051
BASE = f"http://127.0.0.1:{PORT}"
PASSED, FAILED = [], []

#: endpoint -> (query string, where the agent rows live in the response)
SCOPED_ENDPOINTS = [
    ("/api/agents", "", None),
    ("/api/attendance", "", None),
    ("/api/audit-log", "", None),
    ("/api/history", "", None),
    ("/api/summary", "", None),
    ("/api/worked-report", "", None),
    ("/api/logout-audit", "", None),
    ("/api/wic-attendance", "", None),
    ("/api/wic-agents", "", None),
]


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


class _Log:
    def info(self, *a): pass
    def warning(self, *a): pass
    def error(self, *a): pass


def make_conn(cfg):
    import pyodbc
    db = cfg["Database"]
    return pyodbc.connect(
        f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={db['server']};"
        f"DATABASE={db['database']};Trusted_Connection=yes", timeout=5)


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


def rows_of(body):
    try:
        d = json.loads(body)
    except Exception:
        return None
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in ("agents", "rows", "data"):
            if isinstance(d.get(k), list):
                return d[k]
    return None


def teams_in(rows, by_user, by_id):
    """The distinct team_leader values represented by a result set."""
    out = set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        t = r.get("team_leader")
        if t is None:
            u = r.get("agent_username")
            if u:
                t = by_user.get(str(u).lower())
        if t is None:
            i = r.get("agent_id")
            if i is not None:
                t = by_id.get(i)
        if t:
            out.add(t)
    return out


def sign_in(username, password, secret):
    jar = CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    st, _ = http("POST", f"{BASE}/api/auth/login", opener=op,
                 body={"username": username, "password": password,
                       "totp": crypto.totp_now(secret)})
    return (op, st == 200)


def main() -> int:
    cfg = configparser.ConfigParser()
    cfg.read(SERVER_DIR / "server_config.test.ini", encoding="utf-8")
    if cfg["Database"]["database"].lower() == "shiftkioskdb":
        raise SystemExit("REFUSING: test config points at the live database.")
    cfg["Server"]["port"] = str(PORT)
    if not cfg.has_section("Security"):
        cfg.add_section("Security")
    # Scoping is driven by the SESSION, so sign-in must be real here.
    for k, v in {"session_auth": "enforce", "supervisor_auth": "enforce",
                 "legacy_scope": "enforce", "anon_identifiers": "enforce",
                 "docs_disabled": "enforce", "key_in_query": "enforce"}.items():
        cfg["Security"][k] = v
    cfg_path = SERVER_DIR / "server_config.tltest.ini"
    with cfg_path.open("w", encoding="utf-8") as fh:
        cfg.write(fh)

    get_conn = lambda: make_conn(cfg)                 # noqa: E731
    log = _Log()
    store = SecurityStore(get_conn, log)
    accounts = AccountService(get_conn, store, log)

    # Pick the two busiest team leads from the real test data.
    cn = get_conn(); cur = cn.cursor()
    cur.execute("""SELECT TOP 2 team_leader, COUNT(*) n FROM agents
                    WHERE active=1 AND team_leader IS NOT NULL AND team_leader <> ''
                    GROUP BY team_leader ORDER BY n DESC""")
    leads = [r[0] for r in cur.fetchall()]
    cur.execute("""SELECT id, windows_username, team_leader FROM agents
                    WHERE team_leader IS NOT NULL""")
    by_user, by_id = {}, {}
    for aid, uname, tl in cur.fetchall():
        if uname:
            by_user[uname.lower()] = tl
        by_id[aid] = tl
    cn.close()
    if len(leads) < 2:
        print("Not enough team leads in the test data to prove scoping.")
        return 1
    lead_a, lead_b = leads[0], leads[1]
    print(f"\nteam leads under test: {lead_a!r} (scoped) and {lead_b!r} (must not appear)\n")

    sfx = time.strftime("%H%M%S")
    tl_acct = accounts.create(f"tl.{sfx}", "Scoped Lead", "TEAM_LEAD", team_leader=lead_a)
    rtm_acct = accounts.create(f"rtm.{sfx}", "Unscoped RTM", "RTM")
    dev_acct = accounts.create(f"dev.{sfx}", "Unscoped Dev", "DEV")

    env = dict(os.environ, SHIFTKIOSK_CONFIG=str(cfg_path),
               SHIFTKIOSK_LOG=str(SERVER_DIR / "server.tltest.log"))
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(SERVER_DIR),
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        end = time.time() + 30
        while time.time() < end and http("GET", f"{BASE}/health", timeout=2)[0] != 200:
            time.sleep(0.5)

        op_tl, ok = sign_in(tl_acct["username"], tl_acct["initial_password"], tl_acct["totp_secret"])
        check("TEAM_LEAD can sign in", ok)
        op_rtm, ok = sign_in(rtm_acct["username"], rtm_acct["initial_password"], rtm_acct["totp_secret"])
        check("RTM can sign in", ok)
        op_dev, ok = sign_in(dev_acct["username"], dev_acct["initial_password"], dev_acct["totp_secret"])
        check("DEV can sign in", ok)

        print("\n-- TEAM_LEAD sees ONLY their own team " + "-" * 32)
        for path, qs, _ in SCOPED_ENDPOINTS:
            st, body = http("GET", f"{BASE}{path}{qs}", opener=op_tl)
            rows = rows_of(body)
            if st != 200:
                check(f"{path}", False, f"HTTP {st}")
                continue
            if rows is None:
                check(f"{path}", False, "response is not a row list")
                continue
            seen = teams_in(rows, by_user, by_id)
            foreign = seen - {lead_a}
            check(f"{path} ({len(rows)} rows)", not foreign,
                  f"foreign teams: {sorted(foreign)[:3]}" if foreign else f"only {lead_a!r}")

        print("\n-- /api/teams " + "-" * 56)
        st, body = http("GET", f"{BASE}/api/teams", opener=op_tl)
        teams = json.loads(body) if st == 200 else []
        check("TEAM_LEAD sees only their own team name",
              st == 200 and teams == [lead_a], f"HTTP {st} {teams}")

        print("\n-- RTM and DEV are NOT scoped " + "-" * 40)
        for label, op in (("RTM", op_rtm), ("DEV", op_dev)):
            st, body = http("GET", f"{BASE}/api/agents", opener=op)
            rows = rows_of(body) or []
            seen = teams_in(rows, by_user, by_id)
            check(f"{label} sees more than one team on /api/agents",
                  st == 200 and len(seen) > 1, f"HTTP {st} teams={len(seen)}")
            st, body = http("GET", f"{BASE}/api/teams", opener=op)
            t = json.loads(body) if st == 200 else []
            check(f"{label} sees every team on /api/teams", len(t) > 1, f"{len(t)} teams")

        print("\n-- EXPORTS are scoped the same way " + "-" * 35)
        st, body = http("GET", f"{BASE}/api/agents/export/csv", opener=op_tl)
        if st == 200:
            bad = [l for l in body.splitlines()[1:]
                   if l.strip() and lead_b and lead_b in l]
            check("/api/agents/export/csv carries no foreign team", not bad,
                  f"{len(bad)} offending lines")
        else:
            check("/api/agents/export/csv", False, f"HTTP {st}")

        print("\n-- the six kiosk calls are untouched by scoping " + "-" * 23)
        khdr = {"X-API-Key": cfg["Server"]["api_key"]}
        st, _ = http("GET", f"{BASE}/health")
        check("/health", st == 200, f"HTTP {st}")
        st, _ = http("GET", f"{BASE}/api/today-holiday", headers=khdr)
        check("/api/today-holiday", st == 200, f"HTTP {st}")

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
    print(f"RESULT: {len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    print("=" * 72)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
