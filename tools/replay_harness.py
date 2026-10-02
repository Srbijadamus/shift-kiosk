"""
replay_harness.py — the gate for every server change.

Replays EXACTLY what the installed kiosk client sends: same method, same path,
same headers, same query parameters, same JSON body, the legacy key in the
X-API-Key header, and NO device token. If any of these six calls stops working,
60 installed kiosks stop working.

The wire format is taken literally from the installed client:
    /health                      kiosk/main_kiosk.py:400   (no credential at all)
    /api/status            POST  kiosk/main_kiosk.py:386-389, body at :459-463
    /api/agent-lookup            kiosk/main_kiosk.py:414-419
    /api/today-holiday           kiosk/main_kiosk.py:450-451
    /api/agent-location-options  kiosk/main_kiosk.py:703-708
    /api/shift-status            kiosk/main_kiosk.py:818-823

It also replays the NEGATIVE set: calls the kiosk never makes, which the legacy
credential must lose access to. Those are expected to be allowed when
legacy_scope=off/shadow and denied when legacy_scope=enforce.

stdlib only, so it runs under any interpreter.

Usage:
    python tools/replay_harness.py --config server/server_config.test.ini
    python tools/replay_harness.py --config ... --expect-scope enforce
"""

from __future__ import annotations

import argparse
import configparser
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

CLIENT_VERSION = "2.1.1"          # what the installed build sends (main_kiosk.py:462)


# --------------------------------------------------------------------------
def http(method, url, *, headers=None, body=None, timeout=10):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:                      # connection refused, timeout, ...
        return 0, str(e)


def pick_agent(cfg):
    """A real (username, agent_id) from the TEST database, so the replay is realistic."""
    try:
        import pyodbc
    except ImportError:
        return None, None
    db = cfg["Database"]
    for drv in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                db.get("driver", "")):
        if not drv:
            continue
        try:
            extra = ";TrustServerCertificate=yes" if "18" in drv else ""
            cn = pyodbc.connect(
                f"DRIVER={{{drv}}};SERVER={db['server']};DATABASE={db['database']};"
                f"Trusted_Connection=yes{extra}", timeout=5)
            cur = cn.cursor()
            cur.execute("""SELECT TOP 1 windows_username, id FROM agents
                            WHERE active=1 AND windows_username IS NOT NULL
                              AND LTRIM(RTRIM(windows_username)) <> ''
                            ORDER BY id""")
            r = cur.fetchone()
            cn.close()
            if r:
                return r[0], r[1]
        except Exception:
            continue
    return None, None


# --------------------------------------------------------------------------
def run(base, key, username, agent_id, *, expect_scope="off", verbose=True):
    hdr = {"X-API-Key": key}
    results = []

    def check(name, ok, detail):
        results.append((name, ok, detail))
        if verbose:
            print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    print("\n-- SIX KIOSK CALLS (must always succeed) " + "-" * 32)

    # 1. /health — the only call with no credential (main_kiosk.py:400)
    st, _ = http("GET", f"{base}/health", timeout=3)
    check("GET /health (no credential)", st == 200, f"HTTP {st}")

    # 2. POST /api/status — exact body from main_kiosk.py:459-463
    payload = {"agent_username": username, "agent_hostname": "REPLAY-HOST",
               "status": "ON_SHIFT", "note": "replay-harness",
               "work_location": "HOME_OFFICE",
               "timestamp": datetime.now().isoformat(),
               "client_version": CLIENT_VERSION, "wic_center_id": None}
    st, body = http("POST", f"{base}/api/status", headers=hdr, body=payload, timeout=5)
    check("POST /api/status (legacy key, header)", st == 200, f"HTTP {st} {body[:90]}")

    # also replay the closing event so the test data stays consistent
    payload_off = dict(payload, status="OFF", note="replay-harness close",
                       timestamp=datetime.now().isoformat())
    st_off, _ = http("POST", f"{base}/api/status", headers=hdr, body=payload_off, timeout=5)
    check("POST /api/status OFF", st_off == 200, f"HTTP {st_off}")

    # 3. /api/agent-lookup
    q = urllib.parse.urlencode({"username": username})
    st, body = http("GET", f"{base}/api/agent-lookup?{q}", headers=hdr, timeout=5)
    check("GET /api/agent-lookup", st == 200, f"HTTP {st} {body[:70]}")

    # 4. /api/today-holiday
    st, body = http("GET", f"{base}/api/today-holiday", headers=hdr, timeout=4)
    check("GET /api/today-holiday", st == 200, f"HTTP {st} {body[:70]}")

    # 5. /api/agent-location-options
    q = urllib.parse.urlencode({"agent_id": agent_id})
    st, body = http("GET", f"{base}/api/agent-location-options?{q}", headers=hdr, timeout=5)
    check("GET /api/agent-location-options", st == 200, f"HTTP {st} {body[:70]}")

    # 6. /api/shift-status
    q = urllib.parse.urlencode({"username": username})
    st, body = http("GET", f"{base}/api/shift-status?{q}", headers=hdr, timeout=5)
    check("GET /api/shift-status", st == 200, f"HTTP {st} {body[:70]}")

    print("\n-- OUTSIDE THE SIX (legacy credential should lose these) " + "-" * 16)
    outside = [("GET", "/api/history"), ("GET", "/api/audit-log"), ("GET", "/api/stats"),
               ("GET", "/api/summary"), ("GET", "/api/export/csv"),
               ("GET", "/api/agents/export/csv"), ("GET", "/api/worked-report"),
               ("GET", "/api/logout-audit"), ("GET", "/api/wic-centers")]
    denied = allowed = 0
    for method, path in outside:
        st, _ = http(method, f"{base}{path}", headers=hdr, timeout=10)
        if expect_scope == "enforce":
            ok = st == 403
            denied += int(st == 403)
        else:
            ok = st not in (403,)
            allowed += int(st != 403)
        check(f"{method} {path}", ok,
              f"HTTP {st} (expected {'403' if expect_scope == 'enforce' else 'not 403'})")

    print("\n-- DOCS " + "-" * 64)
    for path in ("/openapi.json", "/docs", "/redoc"):
        st, _ = http("GET", f"{base}{path}", timeout=5)
        # docs_disabled is enforce in the test config -> 404
        check(f"GET {path}", st == 404, f"HTTP {st} (expected 404)")

    print("\n-- MASTER KEY IN THE URL (kiosks never do this) " + "-" * 25)
    q = urllib.parse.urlencode({"token": key})
    st, _ = http("GET", f"{base}/api/stats?{q}", timeout=5)
    check("GET /api/stats?token=<master key>", st in (401, 403),
          f"HTTP {st} (expected 401/403)")

    print("\n-- ANONYMOUS IDENTIFIER LEAK " + "-" * 44)
    st, body = http("GET", f"{base}/api/attendance", timeout=15)
    leaked = []
    if st == 200:
        try:
            rows = json.loads(body)
            if rows and isinstance(rows, list) and isinstance(rows[0], dict):
                for f in ("employee_id", "windows_username", "primary_kid",
                          "secondary_kid", "infosys_email", "eon_email"):
                    if f in rows[0]:
                        leaked.append(f)
        except Exception as exc:
            leaked.append(f"parse-error:{exc}")
    check("GET /api/attendance (anonymous) leaks no Pulse credential",
          st == 200 and not leaked, f"HTTP {st} leaked={leaked or 'none'}")

    failed = [r for r in results if not r[1]]
    print("\n" + "=" * 72)
    print(f"REPLAY HARNESS: {len(results) - len(failed)}/{len(results)} passed"
          f"  (legacy_scope expectation: {expect_scope})")
    if failed:
        print("FAILURES:")
        for name, _, detail in failed:
            print(f"  - {name}: {detail}")
    print("=" * 72)
    return len(failed) == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="server/server_config.test.ini")
    ap.add_argument("--base", default=None, help="override base URL")
    ap.add_argument("--key", default=None, help="override API key")
    ap.add_argument("--username", default=None)
    ap.add_argument("--agent-id", type=int, default=None)
    ap.add_argument("--expect-scope", default="off",
                    choices=["off", "shadow", "enforce"])
    args = ap.parse_args()

    cfg = configparser.ConfigParser()
    if not cfg.read(args.config, encoding="utf-8"):
        print(f"config not found: {args.config}")
        return 2

    if cfg["Database"]["database"].lower() == "shiftkioskdb":
        print("REFUSING TO RUN: the config points at the LIVE database ShiftKioskDB.")
        return 3

    base = args.base or f"http://{cfg['Server'].get('host', '127.0.0.1').replace('0.0.0.0', '127.0.0.1')}:{cfg['Server']['port']}"
    key = args.key or cfg["Server"]["api_key"]

    username, agent_id = args.username, args.agent_id
    if not username or not agent_id:
        u, a = pick_agent(cfg)
        username = username or u or "replay.user"
        agent_id = agent_id or a or 1
    print(f"Replaying against {base} as username={username!r} agent_id={agent_id}")

    ok = run(base, key, username, agent_id, expect_scope=args.expect_scope)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
