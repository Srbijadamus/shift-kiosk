"""
run_flag_matrix.py — the gate, run across every flag mode.

Starts a TEST INSTANCE (separate port, separate config, ShiftKioskTest), runs the
replay harness against it, and repeats for each scenario:

    all_off          every flag off   -> the server must behave exactly as before
    all_shadow       every flag shadow-> nothing is blocked, everything is logged
    recommended      the deploy-note defaults (4 enforce, 6 shadow)

The six kiosk calls must pass in ALL THREE. That is the whole point: no flag
setting may ever break an installed kiosk.

Refuses to run if the config points at ShiftKioskDB.
"""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
BASE_CONFIG = SERVER_DIR / "server_config.test.ini"
PYTHON = sys.executable

SCENARIOS = {
    "all_off": dict.fromkeys(
        ["docs_disabled", "legacy_scope", "key_in_query", "anon_identifiers",
         "session_auth", "supervisor_auth", "kiosk_min_data", "device_binding",
         "rate_limit", "anomaly_detection"], "off"),
    "all_shadow": dict.fromkeys(
        ["docs_disabled", "legacy_scope", "key_in_query", "anon_identifiers",
         "session_auth", "supervisor_auth", "kiosk_min_data", "device_binding",
         "rate_limit", "anomaly_detection"], "shadow"),
    "recommended": {
        "docs_disabled": "enforce", "legacy_scope": "enforce",
        "key_in_query": "enforce", "anon_identifiers": "enforce",
        "session_auth": "shadow", "supervisor_auth": "shadow",
        "kiosk_min_data": "shadow", "device_binding": "shadow",
        "rate_limit": "shadow", "anomaly_detection": "shadow",
    },
}


def write_config(scenario: str, modes: dict, port: int) -> Path:
    cfg = configparser.ConfigParser()
    cfg.read(BASE_CONFIG, encoding="utf-8")
    if cfg["Database"]["database"].lower() == "shiftkioskdb":
        raise SystemExit("REFUSING: base config points at the LIVE database.")
    cfg["Server"]["port"] = str(port)
    if not cfg.has_section("Security"):
        cfg.add_section("Security")
    for k, v in modes.items():
        cfg["Security"][k] = v
    out = SERVER_DIR / f"server_config.matrix_{scenario}.ini"
    with out.open("w", encoding="utf-8") as fh:
        cfg.write(fh)
    return out


def wait_up(base: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def run_scenario(name: str, modes: dict, port: int) -> bool:
    cfg_path = write_config(name, modes, port)
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ,
               SHIFTKIOSK_CONFIG=str(cfg_path),
               SHIFTKIOSK_LOG=str(SERVER_DIR / f"server.matrix_{name}.log"))
    print("\n" + "#" * 72)
    print(f"# SCENARIO: {name}  (port {port})")
    print("#" * 72)
    proc = subprocess.Popen([PYTHON, "server.py"], cwd=str(SERVER_DIR), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        if not wait_up(base):
            print(f"  SERVER DID NOT START for scenario {name}")
            return False
        expect = modes["legacy_scope"]
        harness = subprocess.run(
            [PYTHON, str(ROOT / "tools" / "replay_harness.py"),
             "--config", str(cfg_path), "--base", base,
             "--expect-scope", expect],
            cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        out = harness.stdout
        # In off/shadow the docs and identifier checks are expected to "fail"
        # because nothing is blocked — that is correct behaviour, so only the SIX
        # KIOSK CALLS section is treated as the gate.
        six_ok = _six_calls_passed(out)
        print(out[out.find("-- SIX KIOSK CALLS"):out.find("-- OUTSIDE THE SIX")])
        print(f"  SIX KIOSK CALLS: {'ALL PASS' if six_ok else 'FAILURE'}")
        if expect == "enforce":
            full_ok = harness.returncode == 0
            print(f"  FULL HARNESS (enforce expectations): "
                  f"{'PASS' if full_ok else 'FAIL'}")
            if not full_ok:
                print(out[out.find("FAILURES:"):][:1500])
            return six_ok and full_ok
        return six_ok
    finally:
        # Windows terminate() is not graceful, so give the background flusher one
        # full interval to drain the observation buffer before killing it.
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


def _six_calls_passed(out: str) -> bool:
    start = out.find("-- SIX KIOSK CALLS")
    end = out.find("-- OUTSIDE THE SIX")
    if start < 0 or end < 0:
        return False
    section = out[start:end]
    return "[FAIL]" not in section and section.count("[PASS]") >= 7


def main() -> int:
    results = {}
    port = 8021
    for name, modes in SCENARIOS.items():
        results[name] = run_scenario(name, modes, port)
        port += 1
        time.sleep(1)
    print("\n" + "=" * 72)
    print("FLAG MATRIX RESULT")
    for name, ok in results.items():
        print(f"  {name:<14} {'PASS' if ok else 'FAIL'}")
    print("=" * 72)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
