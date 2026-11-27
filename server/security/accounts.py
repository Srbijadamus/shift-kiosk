"""
security.accounts — supervisor accounts and sessions.

WHO OWNS THE ACCOUNTS (decision)
    The ShiftKiosk server (this Python process) owns the account store and is the
    ONLY component that verifies a password or a TOTP code. Pulse (.NET) does not
    re-implement any of it: it calls POST /api/auth/verify on this server and
    receives {username, role, display_name, kid, team_leader}, then issues its own
    existing `gsd_auth` cookie exactly as it does today (AuthModule.cs:41-60).
    REJECTED: a shared table that both stacks read and verify independently — that
    means two implementations of PBKDF2 + TOTP + lockout, i.e. two places to get
    constant-time comparison and lockout wrong, and two places to patch.
    COST, stated plainly: Pulse sign-in now depends on this process being up. Both
    run on the same host today and move together; the break-glass path in
    section 6 of the deploy note covers the failure case.

ROLES
    TEAM_LEAD, RTM, DEV — the three roles the owner named. They match the Pulse
    role strings already in use (documentation/auth_rbac.md; AppUserRoles.Role).
    AGENT deliberately has NO account here: agents never authenticate.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from . import crypto

ROLE_TEAM_LEAD = "TEAM_LEAD"
ROLE_RTM = "RTM"
ROLE_DEV = "DEV"
VALID_ROLES = (ROLE_TEAM_LEAD, ROLE_RTM, ROLE_DEV)

MAX_FAILED = 5
LOCKOUT_MINUTES = 15
SESSION_HOURS = 8


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AuthError(Exception):
    """Generic, deliberately uninformative — the message is what the caller shows."""
    def __init__(self, message: str = "Invalid credentials", code: str = "invalid"):
        super().__init__(message)
        self.code = code


class AccountService:
    def __init__(self, get_conn, store, log):
        self._get_conn = get_conn
        self._store = store
        self._log = log

    # ------------------------------------------------------------ internals
    def _row(self, cur, username: str):
        cur.execute(
            """SELECT id, username, display_name, role, kid, team_leader,
                      pwd_algo, pwd_iterations, pwd_salt, pwd_hash, must_change_pwd,
                      totp_secret_enc, totp_enrolled, failed_count, locked_until,
                      is_active, is_break_glass
                 FROM sec_accounts WHERE username = ?""", username)
        r = cur.fetchone()
        if not r:
            return None
        keys = ("id", "username", "display_name", "role", "kid", "team_leader",
                "pwd_algo", "pwd_iterations", "pwd_salt", "pwd_hash", "must_change_pwd",
                "totp_secret_enc", "totp_enrolled", "failed_count", "locked_until",
                "is_active", "is_break_glass")
        return dict(zip(keys, r))

    # ------------------------------------------------------------ admin ops
    def create(self, username: str, display_name: str, role: str, *,
               kid: str | None = None, team_leader: str | None = None,
               break_glass: bool = False) -> dict:
        """Creates the account and returns the one-time secrets. No self-registration:
        this is reachable only from tools/admin_cli.py, never over HTTP."""
        role = (role or "").strip().upper()
        if role not in VALID_ROLES:
            raise ValueError(f"role must be one of {VALID_ROLES}")
        username = (username or "").strip().lower()
        if not username:
            raise ValueError("username required")

        initial_pwd = crypto.random_token(12)
        salt, pwd_hash, iters = crypto.hash_password(initial_pwd)
        totp_secret = crypto.totp_new_secret()
        try:
            totp_blob = crypto.dpapi_protect(totp_secret.encode("ascii"))
        except Exception as exc:
            raise RuntimeError(
                "DPAPI machine-scope wrapping is unavailable — refusing to store a TOTP "
                f"secret in clear. ({exc})") from exc

        recovery = crypto.new_recovery_codes()
        conn = self._get_conn()
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO sec_accounts
                 (username, display_name, role, kid, team_leader,
                  pwd_algo, pwd_iterations, pwd_salt, pwd_hash, must_change_pwd,
                  totp_secret_enc, totp_enrolled, is_active, is_break_glass)
               OUTPUT INSERTED.id
               VALUES (?,?,?,?,?, 'pbkdf2_sha256', ?, ?, ?, 1, ?, 1, 1, ?)""",
            username, display_name, role, kid, team_leader,
            iters, bytes(salt), bytes(pwd_hash), bytes(totp_blob), 1 if break_glass else 0)
        account_id = cur.fetchone()[0]
        for code in recovery:
            cur.execute(
                "INSERT INTO sec_recovery_codes (account_id, code_hash) VALUES (?,?)",
                account_id, crypto.sha256_hex(crypto.normalise_recovery_code(code)))
        conn.commit()
        conn.close()

        self._store.auth_event("account_create", username=username, role=role,
                               detail=f"break_glass={break_glass}")
        return {
            "id": account_id,
            "username": username,
            "role": role,
            "initial_password": initial_pwd,
            "totp_secret": totp_secret,
            "totp_uri": crypto.totp_provisioning_uri(totp_secret, username),
            "recovery_codes": recovery,
        }

    def set_role(self, username: str, role: str, *, team_leader: str | None = None):
        role = (role or "").strip().upper()
        if role not in VALID_ROLES:
            raise ValueError(f"role must be one of {VALID_ROLES}")
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""UPDATE sec_accounts
                          SET role = ?, team_leader = COALESCE(?, team_leader),
                              updated_at = SYSUTCDATETIME()
                        WHERE username = ?""", role, team_leader, username)
        n = cur.rowcount
        conn.commit(); conn.close()
        if n:
            # Role change invalidates every live session for that account.
            self.revoke_all_sessions(username)
            self._store.auth_event("role_change", username=username, role=role)
        return n

    def set_active(self, username: str, active: bool):
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""UPDATE sec_accounts SET is_active = ?, updated_at = SYSUTCDATETIME()
                        WHERE username = ?""", 1 if active else 0, username)
        n = cur.rowcount
        conn.commit(); conn.close()
        if n and not active:
            self.revoke_all_sessions(username)
        self._store.auth_event("account_active" if active else "account_disabled",
                               username=username)
        return n

    def reset_password(self, username: str) -> str:
        new_pwd = crypto.random_token(12)
        salt, pwd_hash, iters = crypto.hash_password(new_pwd)
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""UPDATE sec_accounts
                          SET pwd_salt=?, pwd_hash=?, pwd_iterations=?, must_change_pwd=1,
                              failed_count=0, locked_until=NULL, updated_at=SYSUTCDATETIME()
                        WHERE username = ?""",
                    bytes(salt), bytes(pwd_hash), iters, username)
        n = cur.rowcount
        conn.commit(); conn.close()
        if not n:
            raise ValueError("no such account")
        self.revoke_all_sessions(username)
        self._store.auth_event("pwd_reset", username=username)
        return new_pwd

    def reset_totp(self, username: str) -> dict:
        """Lost-phone path. New secret + new recovery codes, old ones invalidated."""
        secret = crypto.totp_new_secret()
        blob = crypto.dpapi_protect(secret.encode("ascii"))
        recovery = crypto.new_recovery_codes()
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("SELECT id FROM sec_accounts WHERE username = ?", username)
        r = cur.fetchone()
        if not r:
            conn.close()
            raise ValueError("no such account")
        account_id = r[0]
        cur.execute("""UPDATE sec_accounts SET totp_secret_enc=?, totp_enrolled=1,
                                               updated_at=SYSUTCDATETIME()
                        WHERE id = ?""", bytes(blob), account_id)
        cur.execute("DELETE FROM sec_recovery_codes WHERE account_id = ?", account_id)
        for code in recovery:
            cur.execute("INSERT INTO sec_recovery_codes (account_id, code_hash) VALUES (?,?)",
                        account_id, crypto.sha256_hex(crypto.normalise_recovery_code(code)))
        conn.commit(); conn.close()
        self.revoke_all_sessions(username)
        self._store.auth_event("totp_reset", username=username)
        return {"totp_secret": secret,
                "totp_uri": crypto.totp_provisioning_uri(secret, username),
                "recovery_codes": recovery}

    def change_password(self, username: str, old_pwd: str, new_pwd: str):
        problems = crypto.password_problems(new_pwd)
        if problems:
            raise ValueError("; ".join(problems))
        conn = self._get_conn(); cur = conn.cursor()
        row = self._row(cur, username)
        if not row or not row["is_active"]:
            conn.close(); raise AuthError()
        if not crypto.verify_password(old_pwd, row["pwd_salt"], row["pwd_hash"],
                                      row["pwd_iterations"]):
            conn.close(); raise AuthError()
        salt, pwd_hash, iters = crypto.hash_password(new_pwd)
        cur.execute("""UPDATE sec_accounts
                          SET pwd_salt=?, pwd_hash=?, pwd_iterations=?, must_change_pwd=0,
                              updated_at=SYSUTCDATETIME()
                        WHERE id = ?""",
                    bytes(salt), bytes(pwd_hash), iters, row["id"])
        conn.commit(); conn.close()
        self.revoke_all_sessions(username)
        self._store.auth_event("pwd_change", username=username, role=row["role"])

    def list_accounts(self) -> list[dict]:
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""SELECT username, display_name, role, kid, team_leader, is_active,
                              is_break_glass, must_change_pwd, failed_count, locked_until,
                              last_login_at
                         FROM sec_accounts ORDER BY role, username""")
        keys = ("username", "display_name", "role", "kid", "team_leader", "is_active",
                "is_break_glass", "must_change_pwd", "failed_count", "locked_until",
                "last_login_at")
        out = [dict(zip(keys, r)) for r in cur.fetchall()]
        conn.close()
        return out

    # -------------------------------------------------------- authentication
    def authenticate(self, username: str, password: str, totp_code: str | None,
                     *, source_ip: str | None = None,
                     recovery_code: str | None = None) -> dict:
        """Password + second factor. Raises AuthError with a generic message.

        Order matters: lockout is checked first, then password, then the second
        factor. A failed second factor still counts as a failure, so TOTP cannot
        be brute-forced once the password is known.
        """
        username = (username or "").strip().lower()
        conn = self._get_conn(); cur = conn.cursor()
        try:
            row = self._row(cur, username)
            if not row or not row["is_active"]:
                # Spend comparable time so a missing account is not obvious.
                crypto.hash_password(password or "", iterations=crypto.PBKDF2_ITERATIONS)
                self._store.auth_event("login_fail", username=username,
                                       source_ip=source_ip, detail="unknown_or_inactive")
                raise AuthError()

            if row["locked_until"] and row["locked_until"] > _utcnow():
                self._store.auth_event("login_fail", username=username, role=row["role"],
                                       source_ip=source_ip, detail="locked")
                raise AuthError("Account temporarily locked", code="locked")

            if not crypto.verify_password(password or "", row["pwd_salt"],
                                          row["pwd_hash"], row["pwd_iterations"]):
                self._bump_failure(cur, row, source_ip, "bad_password")
                conn.commit()
                raise AuthError()

            second_ok = False
            used_recovery = False
            if recovery_code:
                used_recovery = self._consume_recovery(cur, row["id"], recovery_code)
                second_ok = used_recovery
            elif row["totp_enrolled"]:
                try:
                    secret = crypto.dpapi_unprotect(bytes(row["totp_secret_enc"])).decode("ascii")
                except Exception as exc:
                    self._log.error("TOTP secret unwrap failed for %s: %s", username, exc)
                    self._store.auth_event("login_fail", username=username,
                                           role=row["role"], source_ip=source_ip,
                                           detail="totp_unwrap_failed")
                    raise AuthError("Authentication unavailable", code="unavailable")
                second_ok = crypto.totp_verify(secret, totp_code or "")
            else:
                second_ok = True          # not yet enrolled; first login completes it

            if not second_ok:
                self._bump_failure(cur, row, source_ip, "bad_totp")
                conn.commit()
                raise AuthError()

            cur.execute("""UPDATE sec_accounts
                              SET failed_count = 0, locked_until = NULL,
                                  last_login_at = SYSUTCDATETIME()
                            WHERE id = ?""", row["id"])
            conn.commit()
            self._store.auth_event("login_ok", username=username, role=row["role"],
                                   source_ip=source_ip,
                                   detail="recovery_code" if used_recovery else "totp")
            return {"id": row["id"], "username": row["username"], "role": row["role"],
                    "display_name": row["display_name"], "kid": row["kid"],
                    "team_leader": row["team_leader"],
                    "must_change_pwd": bool(row["must_change_pwd"]),
                    "used_recovery_code": used_recovery}
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _bump_failure(self, cur, row, source_ip, detail):
        failed = int(row["failed_count"] or 0) + 1
        locked = None
        if failed >= MAX_FAILED:
            locked = _utcnow() + timedelta(minutes=LOCKOUT_MINUTES)
        cur.execute("UPDATE sec_accounts SET failed_count=?, locked_until=? WHERE id=?",
                    failed, locked, row["id"])
        self._store.auth_event("lockout" if locked else "login_fail",
                               username=row["username"], role=row["role"],
                               source_ip=source_ip, detail=detail)

    def _consume_recovery(self, cur, account_id: int, code: str) -> bool:
        h = crypto.sha256_hex(crypto.normalise_recovery_code(code))
        cur.execute("""SELECT id FROM sec_recovery_codes
                        WHERE account_id = ? AND code_hash = ? AND used_at IS NULL""",
                    account_id, h)
        r = cur.fetchone()
        if not r:
            return False
        cur.execute("UPDATE sec_recovery_codes SET used_at = SYSUTCDATETIME() WHERE id = ?",
                    r[0])
        return True

    # --------------------------------------------------------------- sessions
    def create_session(self, account: dict, source_ip: str | None = None) -> str:
        sid = crypto.random_token(32)
        expires = _utcnow() + timedelta(hours=SESSION_HOURS)
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""INSERT INTO sec_sessions (sid_hash, account_id, role, expires_at, source_ip)
                       VALUES (?,?,?,?,?)""",
                    crypto.sha256_hex(sid), account["id"], account["role"], expires,
                    source_ip and source_ip[:64])
        conn.commit(); conn.close()
        return sid

    def resolve_session(self, sid: str | None) -> dict | None:
        if not sid:
            return None
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""SELECT s.id, a.username, a.display_name, s.role, a.kid, a.team_leader,
                              s.expires_at, s.revoked_at, a.is_active
                         FROM sec_sessions s JOIN sec_accounts a ON a.id = s.account_id
                        WHERE s.sid_hash = ?""", crypto.sha256_hex(sid))
        r = cur.fetchone()
        if not r:
            conn.close(); return None
        sess_id, username, display, role, kid, team_leader, expires, revoked, active = r
        if revoked is not None or not active or expires <= _utcnow():
            conn.close(); return None
        cur.execute("UPDATE sec_sessions SET last_seen = SYSUTCDATETIME() WHERE id = ?", sess_id)
        conn.commit(); conn.close()
        return {"username": username, "display_name": display, "role": role,
                "kid": kid, "team_leader": team_leader}

    def revoke_session(self, sid: str, *, source_ip: str | None = None):
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""UPDATE sec_sessions SET revoked_at = SYSUTCDATETIME()
                        WHERE sid_hash = ? AND revoked_at IS NULL""", crypto.sha256_hex(sid))
        conn.commit(); conn.close()
        self._store.auth_event("logout", source_ip=source_ip)

    def revoke_all_sessions(self, username: str):
        conn = self._get_conn(); cur = conn.cursor()
        cur.execute("""UPDATE sec_sessions SET revoked_at = SYSUTCDATETIME()
                        WHERE revoked_at IS NULL
                          AND account_id IN (SELECT id FROM sec_accounts WHERE username = ?)""",
                    username)
        conn.commit(); conn.close()
