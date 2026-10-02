"""
test_broker_identity.py — the regression test for the one property that actually
reduces impersonation in the new client.

The broker must set agent_username from the OS (named-pipe impersonation), NOT
from the body the UI process sends. The first implementation called
ImpersonateNamedPipeClient BEFORE reading the client's message; Windows only
exposes the client token after the server has read from the pipe, so it silently
returned no identity and the body was trusted — exactly the bug the whole
exercise is about. This test exists so that never regresses.

Requires: a running kiosk TEST instance and a running broker configured against
it (see documentation/KIOSK_HARDENING_DEPLOY_NOTE.md, "Test laptop procedure").

Run:  python tests/test_broker_identity.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kiosk-ng"))

PASSED, FAILED = [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


def db_conn():
    import configparser
    import pyodbc
    cfg = configparser.ConfigParser()
    cfg.read(ROOT / "server" / "server_config.test.ini", encoding="utf-8")
    db = cfg["Database"]
    if db["database"].lower() == "shiftkioskdb":
        raise SystemExit("REFUSING: test config points at the live database.")
    return pyodbc.connect(
        f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={db['server']};"
        f"DATABASE={db['database']};Trusted_Connection=yes", timeout=5)


def main() -> int:
    import ngtransport as t

    diag = t.diagnostics()
    print(f"\ntransport diagnostics: {json.dumps(diag)}\n")
    if not diag.get("broker"):
        print("Broker is not running — start kiosk-ng/broker.py first. SKIPPING.")
        return 0

    expected_user = os.getlogin()

    print("-- IDENTITY " + "-" * 58)
    check("broker reports an OS-derived identity",
          diag.get("identity") == expected_user,
          f"identity={diag.get('identity')!r} expected={expected_user!r}")
    check("transport reports the OS-asserted source",
          diag.get("username_source", "").startswith("named-pipe"),
          diag.get("username_source"))

    marker = f"identity-regression-{int(time.time())}"
    ok, queued = t.send_status({
        "agent_username": "ATTACKER-CHOSEN", "agent_hostname": "ATTACKER-HOST",
        "status": "ON_SHIFT", "note": marker, "work_location": "HOME_OFFICE",
        "timestamp": datetime.now().isoformat(), "wic_center_id": None})
    check("status delivered through the broker", ok, f"queued={queued}")

    time.sleep(0.5)
    cn = db_conn(); cur = cn.cursor()
    cur.execute("""SELECT TOP 1 agent_username, agent_hostname, client_version, device_id
                     FROM status_log WHERE note = ? ORDER BY id DESC""", marker)
    row = cur.fetchone(); cn.close()
    check("the event reached the database", row is not None)
    if row:
        user, host, ver, dev = row
        check("agent_username was OVERRIDDEN with the OS user",
              user == expected_user, f"stored={user!r} sent='ATTACKER-CHOSEN'")
        check("agent_hostname was OVERRIDDEN with the real hostname",
              host != "ATTACKER-HOST", f"stored={host!r} sent='ATTACKER-HOST'")
        check("client_version is recorded", bool(ver), f"version={ver!r}")
        check("device_id is recorded", bool(dev), f"device={dev!r}")

    print("\n-- RELAY RESTRICTION " + "-" * 49)
    # The broker must not be usable as a general proxy for the device token.
    import ngtransport
    resp = ngtransport._broker_call({"op": "get", "path": "/api/history"})
    check("broker refuses a path outside the kiosk set",
          resp is not None and not resp.get("ok"), json.dumps(resp))
    resp = ngtransport._broker_call({"op": "get", "path": "/api/agents"})
    check("broker refuses /api/agents",
          resp is not None and not resp.get("ok"), json.dumps(resp))

    print("\n" + "=" * 72)
    print(f"RESULT: {len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    print("=" * 72)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
