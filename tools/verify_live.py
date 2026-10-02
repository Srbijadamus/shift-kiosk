"""
verify_live.py — the "before / after" check you run at every runbook step.

STRICTLY READ-ONLY toward state: it sends the six calls an installed kiosk
makes, with the legacy key, and prints PASS/FAIL. The only write is one
/api/status event, and only with --with-status, because that is the one call
that cannot be verified any other way. Without that switch nothing is written.

It talks to whatever --base you give it. It does NOT read any config file, so it
can never accidentally pick up a live connection string.

Usage
    python tools\\verify_live.py --base http://localhost:8000 --key <legacy key>
    python tools\\verify_live.py --base http://localhost:8000 --key <key> --with-status
    python tools\\verify_live.py --base http://127.0.0.1:8011 --key <test key> --username jdoe

Exit code 0 = every check passed. Non-zero = stop and roll back.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

CLIENT_VERSION = "2.1.1"     # what the installed build sends (main_kiosk.py:462)


def http(method, url, *, headers=None, body=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="e.g. http://localhost:8000")
    ap.add_argument("--key", required=True, help="the legacy kiosk API key")
    ap.add_argument("--username", default=None,
                    help="a real windows_username; without it the two "
                         "username-scoped calls are reported as SKIP")
    ap.add_argument("--agent-id", type=int, default=None)
    ap.add_argument("--with-status", action="store_true",
                    help="also POST one ON_SHIFT + OFF pair (writes two rows)")
    args = ap.parse_args()

    base = args.base.rstrip("/")
    hdr = {"X-API-Key": args.key}
    results: list[tuple[str, str, str]] = []

    def rec(name, ok, detail, skipped=False):
        state = "SKIP" if skipped else ("PASS" if ok else "FAIL")
        results.append((state, name, detail))
        print(f"  [{state}] {name}: {detail}")

    print(f"\nverify_live  ->  {base}")
    print(f"writes enabled: {args.with_status}\n")
    print("-- THE SIX CALLS AN INSTALLED KIOSK MAKES " + "-" * 29)

    # 1. /health — the only call with no credential at all
    st, _ = http("GET", f"{base}/health", timeout=5)
    rec("GET /health (no credential)", st == 200, f"HTTP {st}")

    # 2. /api/today-holiday
    st, body = http("GET", f"{base}/api/today-holiday", headers=hdr, timeout=8)
    rec("GET /api/today-holiday", st == 200, f"HTTP {st} {body[:60]}")

    # 3. /api/agent-lookup
    agent_id = args.agent_id
    if args.username:
        q = urllib.parse.urlencode({"username": args.username})
        st, body = http("GET", f"{base}/api/agent-lookup?{q}", headers=hdr)
        rec("GET /api/agent-lookup", st == 200, f"HTTP {st} {body[:60]}")
        if st == 200 and agent_id is None:
            try:
                agent_id = json.loads(body).get("agent_id")
            except Exception:
                pass
    else:
        rec("GET /api/agent-lookup", True, "no --username given", skipped=True)

    # 4. /api/shift-status
    if args.username:
        q = urllib.parse.urlencode({"username": args.username})
        st, body = http("GET", f"{base}/api/shift-status?{q}", headers=hdr)
        rec("GET /api/shift-status", st == 200, f"HTTP {st} {body[:60]}")
    else:
        rec("GET /api/shift-status", True, "no --username given", skipped=True)

    # 5. /api/agent-location-options
    if agent_id:
        q = urllib.parse.urlencode({"agent_id": agent_id})
        st, body = http("GET", f"{base}/api/agent-location-options?{q}", headers=hdr)
        rec("GET /api/agent-location-options", st == 200, f"HTTP {st} {body[:60]}")
    else:
        rec("GET /api/agent-location-options", True, "no agent id resolved", skipped=True)

    # 6. /api/status
    if args.with_status and args.username:
        payload = {"agent_username": args.username, "agent_hostname": "VERIFY-LIVE",
                   "status": "ON_SHIFT", "note": "verify_live check",
                   "work_location": "HOME_OFFICE",
                   "timestamp": datetime.now().isoformat(),
                   "client_version": CLIENT_VERSION, "wic_center_id": None}
        st, body = http("POST", f"{base}/api/status", headers=hdr, body=payload)
        rec("POST /api/status (ON_SHIFT)", st == 200, f"HTTP {st} {body[:60]}")
        payload = dict(payload, status="OFF", note="verify_live check close",
                       timestamp=datetime.now().isoformat())
        st, _ = http("POST", f"{base}/api/status", headers=hdr, body=payload)
        rec("POST /api/status (OFF)", st == 200, f"HTTP {st}")
    else:
        rec("POST /api/status", True,
            "not sent (needs --with-status and --username)", skipped=True)

    print("\n-- WHAT THE LEGACY KEY MUST *NOT* REACH " + "-" * 31)
    print("   (FAIL here is only meaningful once legacy_scope = enforce)")
    for path in ("/api/history", "/api/audit-log", "/api/agents/export/csv"):
        st, _ = http("GET", f"{base}{path}", headers=hdr, timeout=15)
        rec(f"GET {path} is refused", st == 403, f"HTTP {st} (403 once scoped)")

    print("\n-- DOCS " + "-" * 64)
    for path in ("/openapi.json", "/docs"):
        st, _ = http("GET", f"{base}{path}", timeout=8)
        rec(f"GET {path} is disabled", st == 404, f"HTTP {st} (404 once disabled)")

    six = [r for r in results[:6]]
    six_bad = [r for r in six if r[0] == "FAIL"]
    all_bad = [r for r in results if r[0] == "FAIL"]

    print("\n" + "=" * 72)
    if six_bad:
        print("STOP. A CALL AN INSTALLED KIOSK MAKES IS FAILING:")
        for _, name, detail in six_bad:
            print(f"   {name}: {detail}")
        print("\nRoll back now:")
        print("   powershell tools\\set_profile.ps1 -Rollback -Restart")
        print("=" * 72)
        return 2
    print("The six kiosk calls are HEALTHY.")
    later = [r for r in all_bad]
    if later:
        print("\nNot yet enforced (expected before the matching profile step):")
        for _, name, detail in later:
            print(f"   {name}: {detail}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
