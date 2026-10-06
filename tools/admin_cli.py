"""
admin_cli.py — the ONLY way to create supervisor accounts, enrol devices and
create `agents` rows (via the Novi agent tool / new_agent.ps1).

Deliberately not reachable over HTTP. There is no self-registration and no
"create admin" endpoint: an attacker who reaches the web surface must not be
able to mint themselves an account. This script runs locally on the server, as
an administrator.

Usage (always pass the config that selects the database):

    set SHIFTKIOSK_CONFIG=C:\\ShiftKiosk\\server\\server_config.ini
    python tools\\admin_cli.py account create --username t.rossberg ^
            --name "Tobias Rossberg" --role TEAM_LEAD --kid T31561 ^
            --team-leader "Tobias Rossberg"
    python tools\\admin_cli.py account list
    python tools\\admin_cli.py account reset-totp --username t.rossberg
    python tools\\admin_cli.py breakglass
    python tools\\admin_cli.py agent create --username A12345 --first-name Jane ^
            --last-name Doe --team-leader "Delia Panaitescu" --employee-id 1234567
    python tools\\admin_cli.py device enroll --hostname LT-4711 --out C:\\temp\\LT-4711.token
    python tools\\admin_cli.py device list
    python tools\\admin_cli.py device revoke --device-id <id>
    python tools\\admin_cli.py legacy-report

Safety: refuses to touch ShiftKioskDB unless --i-mean-production is given, so a
forgotten environment variable cannot write to the live database by accident.
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from security import crypto                      # noqa: E402
from security.accounts import AccountService, VALID_ROLES   # noqa: E402
from security.store import SecurityStore         # noqa: E402


class _Log:
    def info(self, *a): pass
    def warning(self, msg, *a): print("WARN:", msg % a if a else msg)
    def error(self, msg, *a): print("ERROR:", msg % a if a else msg)


def load_cfg(path: str | None):
    cfg = configparser.ConfigParser()
    p = path or os.environ.get("SHIFTKIOSK_CONFIG",
                               "C:/ShiftKiosk/server/server_config.ini")
    if not cfg.read(p, encoding="utf-8"):
        raise SystemExit(f"config not found: {p}")
    return cfg, p


def make_conn(cfg):
    import pyodbc
    db = cfg["Database"]
    last = None
    for drv in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                db.get("driver", "")):
        if not drv:
            continue
        extra = ";TrustServerCertificate=yes" if "18" in drv else ""
        try:
            return pyodbc.connect(
                f"DRIVER={{{drv}}};SERVER={db['server']};DATABASE={db['database']};"
                f"Trusted_Connection=yes{extra}", timeout=5)
        except Exception as exc:
            last = exc
    raise SystemExit(f"cannot connect to {db['database']}: {last}")


def services(cfg):
    log = _Log()
    get_conn = lambda: make_conn(cfg)              # noqa: E731
    store = SecurityStore(get_conn, log)
    return get_conn, store, AccountService(get_conn, store, log)


def restrict_acl(path: Path):
    """Administrators + SYSTEM only. The owner reads it once and deletes it."""
    try:
        subprocess.run(["icacls", str(path), "/inheritance:r",
                        "/grant:r", "*S-1-5-32-544:(F)",   # BUILTIN\\Administrators
                        "/grant:r", "*S-1-5-18:(F)"],      # SYSTEM
                       check=True, capture_output=True)
        return True
    except Exception as exc:
        print(f"  WARNING: could not restrict ACL on {path}: {exc}")
        return False


# --------------------------------------------------------------------------
def cmd_account_create(args, cfg):
    _, _, accounts = services(cfg)
    res = accounts.create(args.username, args.name, args.role, kid=args.kid,
                          team_leader=args.team_leader, break_glass=False)
    print_enrollment(res)


def print_enrollment(res: dict):
    print("\n" + "=" * 70)
    print("  ACCOUNT CREATED - these secrets are shown ONCE")
    print("=" * 70)
    print(f"  username          : {res['username']}")
    print(f"  role              : {res['role']}")
    print(f"  initial password  : {res['initial_password']}")
    print("                      (must be changed at first sign-in)")
    print(f"  TOTP secret       : {res['totp_secret']}")
    print(f"  TOTP uri          : {res['totp_uri']}")
    qr = crypto.qr_ascii(res["totp_uri"])
    if qr:
        print("\n" + qr)
    else:
        print("  (install the `qrcode` package for an on-screen QR, or type the")
        print("   secret into the authenticator app manually)")
    print("\n  RECOVERY CODES (single use, store offline):")
    for c in res["recovery_codes"]:
        print(f"    {c}")
    print("=" * 70 + "\n")


def cmd_account_list(args, cfg):
    _, _, accounts = services(cfg)
    rows = accounts.list_accounts()
    if not rows:
        print("no accounts")
        return
    print(f"{'username':<20}{'role':<12}{'active':<8}{'bg':<4}{'must_chg':<10}{'locked_until'}")
    for r in rows:
        print(f"{r['username']:<20}{r['role']:<12}{str(bool(r['is_active'])):<8}"
              f"{str(bool(r['is_break_glass'])):<4}{str(bool(r['must_change_pwd'])):<10}"
              f"{r['locked_until'] or '-'}")


def cmd_account_set_role(args, cfg):
    _, _, accounts = services(cfg)
    n = accounts.set_role(args.username, args.role, team_leader=args.team_leader)
    print("updated" if n else "no such account")


def cmd_account_enable(args, cfg):
    _, _, accounts = services(cfg)
    accounts.set_active(args.username, True); print("enabled")


def cmd_account_disable(args, cfg):
    _, _, accounts = services(cfg)
    accounts.set_active(args.username, False); print("disabled; sessions revoked")


def cmd_account_reset_password(args, cfg):
    _, _, accounts = services(cfg)
    pwd = accounts.reset_password(args.username)
    print(f"\n  new temporary password for {args.username}: {pwd}")
    print("  (must be changed at next sign-in; all sessions revoked)\n")


def cmd_account_reset_totp(args, cfg):
    _, _, accounts = services(cfg)
    res = accounts.reset_totp(args.username)
    print("\n  LOST-PHONE RESET - new second factor")
    print(f"  TOTP secret : {res['totp_secret']}")
    print(f"  TOTP uri    : {res['totp_uri']}")
    qr = crypto.qr_ascii(res["totp_uri"])
    if qr:
        print("\n" + qr)
    print("\n  NEW RECOVERY CODES (old ones are now invalid):")
    for c in res["recovery_codes"]:
        print(f"    {c}")
    print()


def cmd_breakglass(args, cfg):
    """Emergency DEV account. Password written to a file only Administrators can read."""
    _, _, accounts = services(cfg)
    username = args.username or "breakglass"
    res = accounts.create(username, "Break-glass admin", "DEV", break_glass=True)
    out = Path(args.out or r"C:\ShiftKiosk\server\BREAKGLASS.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "ShiftKiosk BREAK-GLASS ACCOUNT\n"
        "=============================\n"
        "Read this once, store it in your password manager, then DELETE this file.\n"
        "It is not reachable from any kiosk and it is not in the repository.\n\n"
        f"username         : {res['username']}\n"
        f"initial password : {res['initial_password']}\n"
        f"TOTP secret      : {res['totp_secret']}\n"
        f"TOTP uri         : {res['totp_uri']}\n\n"
        "RECOVERY CODES (single use):\n" +
        "".join(f"  {c}\n" for c in res["recovery_codes"]) +
        "\nIf authentication is misconfigured and you cannot sign in at all:\n"
        "  1. open server_config.ini\n"
        "  2. set   session_auth = off   and   supervisor_auth = off\n"
        "  3. restart the ShiftKioskServer scheduled task\n"
        "The server then behaves exactly as it did before this change.\n",
        encoding="utf-8")
    restrict_acl(out)
    print(f"\n  Break-glass account '{username}' created.")
    print(f"  Credentials written to: {out}")
    print("  ACL restricted to Administrators + SYSTEM. Read it once and delete it.\n")


# ------------------------------------------------------------------- agents
def cmd_agent_create(args, cfg):
    """The ONLY way a new `agents` row is created. Manual, one username per run.
    The server never auto-creates agents from kiosk requests (an unknown
    windows_username on a kiosk simply gets rejected with 'nicht im System
    registriert' - see server.py); this stays the single human-operated path."""
    conn = make_conn(cfg); cur = conn.cursor()
    cur.execute("SELECT id, active FROM agents WHERE windows_username = ?", args.username)
    existing = cur.fetchone()
    if existing:
        conn.close()
        print(f"  REFUSED: windows_username {args.username} already exists "
              f"(agents.id={existing[0]}, active={bool(existing[1])}). Nothing changed.")
        raise SystemExit(3)
    cur.execute(
        """INSERT INTO agents (first_name, last_name, team_leader, employee_id,
                               windows_username, location, engagement, active,
                               created_at, updated_at, primary_kid, secondary_kid,
                               infosys_email, eon_email, wic_location, agent_group)
           OUTPUT INSERTED.id
           VALUES (?,?,?,?,?,?,?,1,GETDATE(),GETDATE(),?,?,?,?,?,?)""",
        args.first_name, args.last_name, args.team_leader, args.employee_id,
        args.username, args.location or '', args.engagement or '',
        args.primary_kid or args.username, args.secondary_kid,
        args.infosys_email, args.eon_email, args.wic_location, args.agent_group)
    new_id = cur.fetchone()[0]
    conn.commit(); conn.close()
    print(f"\n  Agent created: id={new_id}  windows_username={args.username}  "
          f"{args.first_name} {args.last_name}")
    print(f"  team_leader={args.team_leader}  employee_id={args.employee_id or '-'}  "
          f"engagement={args.engagement or '-'}  group={args.agent_group}")
    if not args.location and not args.wic_location:
        print("  location/wic_location left blank (no WIC centre given). Kiosk ON_SHIFT "
              "will silently use HOME_OFFICE until a wic_agent_roles row is added for a "
              "real WIC centre - this does not block the agent.")
    print()


# ------------------------------------------------------------------ devices
def cmd_device_enroll(args, cfg):
    get_conn, store, _ = services(cfg)
    device_id = args.device_id or crypto.random_token(12)
    token = crypto.random_token(32)
    conn = get_conn(); cur = conn.cursor()
    # Atomic: never a second active device for the same hostname.
    cur.execute("""INSERT INTO sec_devices (device_id, hostname, token_hash, created_by, note)
                   SELECT ?,?,?,?,?
                    WHERE NOT EXISTS (SELECT 1 FROM sec_devices WITH (UPDLOCK, HOLDLOCK)
                                       WHERE UPPER(hostname) = UPPER(?) AND revoked_at IS NULL)""",
                device_id, args.hostname, crypto.sha256_hex(token),
                os.environ.get("USERNAME", "admin"), args.note, args.hostname)
    inserted = cur.rowcount
    conn.commit(); conn.close()
    if inserted != 1:
        print(f"  REFUSED: hostname {args.hostname} already has an active device. Nothing changed.")
        raise SystemExit(3)
    store.auth_event("device_enrol", username=os.environ.get("USERNAME"),
                     detail=f"device_id={device_id} hostname={args.hostname}")

    payload = {"device_id": device_id, "device_token": token,
               "hostname": args.hostname}
    out = Path(args.out or f"{args.hostname}.token.json")
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    restrict_acl(out)
    print(f"\n  Device enrolled: {device_id}  (hostname {args.hostname})")
    print(f"  Token file: {out}")
    print("  Copy it to the laptop, run the installer, then DELETE the copy.")
    print("  Only the SHA-256 hash is stored on the server.\n")


def cmd_device_list(args, cfg):
    get_conn, _, _ = services(cfg)
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""SELECT device_id, hostname, bound_username, created_at, last_seen,
                          last_source_ip, revoked_at
                     FROM sec_devices ORDER BY created_at DESC""")
    rows = cur.fetchall(); conn.close()
    if not rows:
        print("no devices enrolled")
        return
    print(f"{'device_id':<22}{'hostname':<20}{'bound_user':<18}{'last_seen':<22}{'state'}")
    for r in rows:
        print(f"{r[0]:<22}{r[1]:<20}{(r[2] or '-'):<18}{str(r[4] or '-'):<22}"
              f"{'REVOKED' if r[6] else 'active'}")


def cmd_device_check(args, cfg):
    """Exit 0 when the hostname has no active device, 3 when it has one."""
    get_conn, _, _ = services(cfg)
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""SELECT COUNT(*) FROM sec_devices
                    WHERE UPPER(hostname) = UPPER(?) AND revoked_at IS NULL""", args.hostname)
    n = cur.fetchone()[0]; conn.close()
    if n:
        print(f"  hostname {args.hostname}: {n} active device(s)")
        raise SystemExit(3)
    print(f"  hostname {args.hostname}: no active device")


def cmd_device_revoke(args, cfg):
    get_conn, store, _ = services(cfg)
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""UPDATE sec_devices SET revoked_at = SYSUTCDATETIME(), revoked_by = ?
                    WHERE device_id = ? AND revoked_at IS NULL""",
                os.environ.get("USERNAME", "admin"), args.device_id)
    n = cur.rowcount
    conn.commit(); conn.close()
    store.auth_event("device_revoke", username=os.environ.get("USERNAME"),
                     detail=f"device_id={args.device_id}")
    print(f"revoked {n} device(s). The server cache clears within 60 s.")
    print("The kiosk keeps working on the legacy credential — revocation never "
          "locks an agent out of starting a shift.")


# ------------------------------------------------------------------ reports
def cmd_legacy_report(args, cfg):
    """The retirement criterion: who still uses the legacy path."""
    get_conn, _, _ = services(cfg)
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""SELECT credential_type, COUNT(*) hosts, SUM(request_count) reqs,
                          MAX(last_seen) last_seen
                     FROM sec_kiosk_registry GROUP BY credential_type""")
    print("\n  BY CREDENTIAL TYPE")
    print(f"  {'credential':<18}{'hosts':<8}{'requests':<12}{'last seen'}")
    for r in cur.fetchall():
        print(f"  {r[0]:<18}{r[1]:<8}{r[2]:<12}{r[3]}")
    cur.execute("""SELECT hostname, client_version, request_count, last_seen, last_source_ip
                     FROM sec_kiosk_registry WHERE credential_type = 'legacy_key'
                    ORDER BY last_seen DESC""")
    rows = cur.fetchall()
    print(f"\n  LEGACY KIOSKS STILL ACTIVE: {len(rows)}")
    print(f"  {'hostname':<22}{'version':<12}{'requests':<12}{'last seen':<22}{'ip'}")
    for r in rows:
        print(f"  {r[0]:<22}{(r[1] or '?'):<12}{r[2]:<12}{str(r[3]):<22}{r[4] or '-'}")
    print("\n  Rotate the legacy key only when this list has been EMPTY for 30 days.\n")
    conn.close()


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="ShiftKiosk security admin")
    ap.add_argument("--config", default=None)
    ap.add_argument("--i-mean-production", action="store_true",
                    help="required to operate on ShiftKioskDB")
    sub = ap.add_subparsers(dest="group", required=True)

    acc = sub.add_parser("account").add_subparsers(dest="cmd", required=True)
    p = acc.add_parser("create"); p.add_argument("--username", required=True)
    p.add_argument("--name", required=True); p.add_argument("--role", required=True,
                                                            choices=VALID_ROLES)
    p.add_argument("--kid"); p.add_argument("--team-leader"); p.set_defaults(fn=cmd_account_create)
    p = acc.add_parser("list"); p.set_defaults(fn=cmd_account_list)
    p = acc.add_parser("set-role"); p.add_argument("--username", required=True)
    p.add_argument("--role", required=True, choices=VALID_ROLES)
    p.add_argument("--team-leader"); p.set_defaults(fn=cmd_account_set_role)
    p = acc.add_parser("enable"); p.add_argument("--username", required=True); p.set_defaults(fn=cmd_account_enable)
    p = acc.add_parser("disable"); p.add_argument("--username", required=True); p.set_defaults(fn=cmd_account_disable)
    p = acc.add_parser("reset-password"); p.add_argument("--username", required=True); p.set_defaults(fn=cmd_account_reset_password)
    p = acc.add_parser("reset-totp"); p.add_argument("--username", required=True); p.set_defaults(fn=cmd_account_reset_totp)

    agt = sub.add_parser("agent").add_subparsers(dest="cmd", required=True)
    p = agt.add_parser("create"); p.add_argument("--username", required=True,
                                                  help="windows_username, e.g. A12345")
    p.add_argument("--first-name", dest="first_name", required=True)
    p.add_argument("--last-name", dest="last_name", required=True)
    p.add_argument("--team-leader", dest="team_leader", required=True)
    p.add_argument("--employee-id", dest="employee_id")
    p.add_argument("--location", default="")
    p.add_argument("--engagement", default="")
    p.add_argument("--primary-kid", dest="primary_kid")
    p.add_argument("--secondary-kid", dest="secondary_kid")
    p.add_argument("--infosys-email", dest="infosys_email")
    p.add_argument("--eon-email", dest="eon_email")
    p.add_argument("--wic-location", dest="wic_location")
    p.add_argument("--group", dest="agent_group", required=True,
                    choices=["WIC", "VOICE", "VWIC", "BO"],
                    help="agent_group classification, required for every new agent")
    p.set_defaults(fn=cmd_agent_create)

    dev = sub.add_parser("device").add_subparsers(dest="cmd", required=True)
    p = dev.add_parser("enroll"); p.add_argument("--hostname", required=True)
    p.add_argument("--device-id"); p.add_argument("--note"); p.add_argument("--out")
    p.set_defaults(fn=cmd_device_enroll)
    p = dev.add_parser("list"); p.set_defaults(fn=cmd_device_list)
    p = dev.add_parser("check"); p.add_argument("--hostname", required=True); p.set_defaults(fn=cmd_device_check)
    p = dev.add_parser("revoke"); p.add_argument("--device-id", required=True); p.set_defaults(fn=cmd_device_revoke)

    p = sub.add_parser("breakglass"); p.add_argument("--username"); p.add_argument("--out")
    p.set_defaults(fn=cmd_breakglass)
    p = sub.add_parser("legacy-report"); p.set_defaults(fn=cmd_legacy_report)

    args = ap.parse_args()
    cfg, path = load_cfg(args.config)
    dbname = cfg["Database"]["database"]
    if dbname.lower() == "shiftkioskdb" and not args.i_mean_production:
        raise SystemExit(
            f"REFUSING: config {path} points at the LIVE database {dbname}.\n"
            "Re-run with --i-mean-production if that is what you intend.")
    print(f"[database: {dbname}]")
    args.fn(args, cfg)


if __name__ == "__main__":
    main()
