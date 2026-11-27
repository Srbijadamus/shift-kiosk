"""
security.core — credential classification, the request guard, scrubbing,
rate limiting and anomaly detection.

THE SIX KIOSK ENDPOINTS (the contract that must never break)
    /health, /api/status, /api/agent-lookup, /api/today-holiday,
    /api/agent-location-options, /api/shift-status

    Verified in documentation/KIOSK_SECURITY_SOLUTION.md section 2 across all
    seven client copies on disk and 25 commits of git history
    (kiosk/main_kiosk.py:388-389, 400, 414-417, 450-451, 703-706, 818-821).
    Two of those — /health and /api/today-holiday — were missing from the
    original four-endpoint assumption; locking either would break all 60 kiosks.
"""

from __future__ import annotations

import threading
import time

from . import crypto, flags as flagmod

# --------------------------------------------------------------------------
# Credential kinds
# --------------------------------------------------------------------------
CRED_NONE = "none"
CRED_LEGACY_KEY = "legacy_key"
CRED_SESSION_TOKEN = "session_token"
CRED_DEVICE_TOKEN = "device_token"
CRED_SUPERVISOR = "supervisor"
CRED_UNKNOWN = "unknown"

#: The only paths the legacy kiosk credential may reach when `legacy_scope`
#: is in enforce. Everything else is denied to it (but still reachable with a
#: supervisor session).
KIOSK_ALLOWED_PATHS = frozenset({
    "/health",
    "/api/status",
    "/api/agent-lookup",
    "/api/today-holiday",
    "/api/agent-location-options",
    "/api/shift-status",
})

#: Read-only kiosk endpoints the DASHBOARD legitimately calls with its session
#: token (server.py showLocationModal -> /api/agent-location-options). A session
#: token is allowed on these despite legacy_scope; the mirror rule below would
#: otherwise break manual check-in. /api/status (the write path) is deliberately
#: NOT here, so the "mint a session token -> POST /api/status as anyone" attack
#: stays closed.
DASHBOARD_KIOSK_PATHS = frozenset({
    "/api/agent-location-options",
})

#: Columns that are a Pulse login credential or direct PII. Removed from
#: responses to unauthenticated callers when `anon_identifiers` is active.
#: employee_id and primary_kid/secondary_kid satisfy Pulse rules (b) and (c)
#: in Backend/Services/AuthService.cs:63-86.
IDENTIFIER_FIELDS = ("employee_id", "primary_kid", "secondary_kid",
                     "infosys_email", "eon_email", "windows_username")

#: Paths whose reads are security-relevant and are logged even when allowed.
SENSITIVE_READ_PATHS = frozenset({
    "/api/history", "/api/audit-log", "/api/export/csv",
    "/api/export/attendance/csv", "/api/export/summary/csv",
    "/api/agents/export/csv", "/api/wic-coverage/export/xlsx",
    "/api/worked-report", "/api/worked-report/csv", "/api/worked-report/xlsx",
    "/api/logout-audit", "/api/logout-audit/csv", "/api/logout-audit/xlsx",
    "/api/wic-attendance", "/api/wic-attendance/csv", "/api/wic-attendance/xlsx",
    "/api/import-agents",
})

DOC_PATHS = frozenset({"/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"})


# --------------------------------------------------------------------------
# Rate limiting — in-memory sliding window, O(1) per request
# --------------------------------------------------------------------------
class RateLimiter:
    """Fixed-window counter per (bucket, key). Cost: one dict get + int add.

    Deliberately generous: a kiosk makes ~5 calls at startup plus one per status
    change (main_kiosk.py). Limits are set an order of magnitude above that so a
    legitimate kiosk can never hit them, per the fail-safe rule.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._windows: dict[tuple[str, str], tuple[int, int]] = {}

    def check(self, bucket: str, key: str, limit: int, window_s: int) -> bool:
        """True = allowed."""
        now = int(time.time())
        slot = now // window_s
        k = (bucket, key or "-")
        with self._lock:
            cur = self._windows.get(k)
            if cur is None or cur[0] != slot:
                self._windows[k] = (slot, 1)
                if len(self._windows) > 50_000:       # bound memory
                    self._windows = {kk: vv for kk, vv in self._windows.items()
                                     if vv[0] >= slot - 1}
                return True
            if cur[1] >= limit:
                return False
            self._windows[k] = (slot, cur[1] + 1)
            return True


#: bucket -> (limit, window seconds)
#:
#: The "status" bucket is per SOURCE IP, and client_ip deliberately ignores
#: X-Forwarded-For. Independent review, finding 9: if the kiosks ever egress
#: through a NAT or a VPN concentrator they SHARE one bucket, and 60 laptops
#: checking in within the same minute at shift start would trip a tight limit.
#: 1200/min is ten times the worst realistic burst (60 kiosks x ~2 calls), so a
#: legitimate shift start can never hit it; it still stops a scripted flood.
#: Before moving rate_limit to enforce, check sec_observation_log for how many
#: distinct source IPs the kiosks actually present.
RATE_LIMITS = {
    "auth": (10, 60),          # supervisor login attempts per IP per minute
    "session": (30, 60),       # /api/session
    "status": (1200, 60),      # /api/status per source IP - NAT-safe, see above
    "heavy": (60, 60),         # exports / history / audit-log
}


# --------------------------------------------------------------------------
# Scrubbing
# --------------------------------------------------------------------------
def scrub_rows(rows, fields=IDENTIFIER_FIELDS):
    """Remove identifier fields from a list of dicts. Returns a new list.

    Cost: one dict comprehension per row. Applied only on the anonymous path of
    three endpoints, never on the kiosk path.
    """
    if not rows:
        return rows
    drop = set(fields)
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append({k: v for k, v in r.items() if k not in drop})
        else:
            out.append(r)
    return out


# --------------------------------------------------------------------------
# The guard
# --------------------------------------------------------------------------
class Decision:
    __slots__ = ("allowed", "decision", "rule_id", "reason", "status_code")

    def __init__(self, allowed=True, decision="allow", rule_id=None, reason=None,
                 status_code=None):
        self.allowed = allowed
        self.decision = decision
        self.rule_id = rule_id
        self.reason = reason
        self.status_code = status_code


class SecurityLayer:
    """Single object the server talks to. Created once at import time."""

    def __init__(self, *, api_key: str, verify_session_token, flags, store,
                 accounts, log):
        self._api_key = api_key
        self._verify_session_token = verify_session_token
        self.flags: flagmod.Flags = flags
        self.store = store
        self.accounts = accounts
        self._log = log
        self.rate = RateLimiter()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def client_ip(request) -> str | None:
        """SERVER-OBSERVED source address.

        X-Forwarded-For is deliberately NOT trusted: nothing in this deployment
        terminates in a proxy we control today, so honouring the header would let
        a caller choose the IP that lands in the audit trail.
        """
        try:
            return request.client.host if request.client else None
        except Exception:
            return None

    def classify(self, request) -> tuple[str, dict | None, dict | None]:
        """Return (credential_kind, device_row, supervisor_session).

        Order: supervisor session > device token > legacy key / session token.
        """
        # 1. supervisor cookie
        sess = None
        try:
            sid = request.cookies.get("sk_sup")
            if sid:
                sess = self.accounts.resolve_session(sid)
        except Exception:
            sess = None
        if sess:
            return CRED_SUPERVISOR, None, sess

        # 2. device token
        device = None
        try:
            dtok = request.headers.get("x-device-token")
            if dtok:
                device = self.store.device_by_token_hash(crypto.sha256_hex(dtok))
                if device:
                    return CRED_DEVICE_TOKEN, device, None
        except Exception:
            device = None

        # 3. legacy key / anonymous session token
        key = request.headers.get("x-api-key")
        in_query = False
        if not key:
            key = request.query_params.get("token")
            in_query = bool(key)
        if not key:
            return CRED_NONE, None, None
        if crypto.const_eq(key, self._api_key):
            return (CRED_LEGACY_KEY if not in_query else CRED_LEGACY_KEY), None, None
        try:
            if self._verify_session_token(key):
                return CRED_SESSION_TOKEN, None, None
        except Exception:
            pass
        return CRED_UNKNOWN, None, None

    @staticmethod
    def master_key_in_query(request, api_key: str) -> bool:
        tok = request.query_params.get("token")
        return bool(tok) and crypto.const_eq(tok, api_key)

    # ------------------------------------------------------------ the rules
    def evaluate(self, request, kind: str) -> Decision:
        """Applies every flag in order. Returns the first blocking decision.

        `shadow` never blocks: it returns allowed=True with decision='would_block'.
        """
        path = request.url.path
        f = self.flags

        # --- docs ----------------------------------------------------------
        if path in DOC_PATHS and not f.is_off("docs_disabled"):
            return self._verdict(f, "docs_disabled", "R-DOCS",
                                 "API schema and interactive docs are disabled", 404)

        # --- master key in the URL query ------------------------------------
        if not f.is_off("key_in_query") and self.master_key_in_query(request, self._api_key):
            return self._verdict(f, "key_in_query", "R-KEYQ",
                                 "master key must not travel in the URL", 401)

        # --- legacy credential scope ----------------------------------------
        # SCOPE IS THE KIOSK CREDENTIAL ONLY.
        # CRED_SESSION_TOKEN deliberately does NOT belong here: it is the
        # DASHBOARD's credential. The dashboard JS puts the token from
        # /api/session into X-API-Key and calls ~25 endpoints with it
        # (server.py:2791, 3595, 3621 and the fetch/window.open calls that follow).
        # Including it here returned 403 for every one of them and killed the
        # dashboard -- proven by tests/test_consumers.py --profile dan2 before
        # this change. Closing the "anyone can mint a session token" hole is the
        # job of the session_auth flag, not of this rule.
        if not f.is_off("legacy_scope"):
            if kind == CRED_LEGACY_KEY and path not in KIOSK_ALLOWED_PATHS:
                return self._verdict(f, "legacy_scope", "R-SCOPE",
                                     f"legacy credential may not call {path}", 403)
            # ...and the mirror image, which closes the attack the tester used.
            #
            # THE ATTACK: anonymous GET /api/session returns an 8 h token
            # (server.py), verify_api_key accepts it, and the attacker POSTs
            # /api/status as any colleague. No credential of any kind required.
            #
            # THE FIX: a session token is the DASHBOARD's credential, and the
            # dashboard never calls a kiosk endpoint - verified over every path
            # in DASHBOARD_HTML. The kiosk, conversely, never calls /api/session:
            # zero hits across all five client copies on disk and all 25 commits
            # of kiosk/main_kiosk.py. The two surfaces are disjoint, so denying a
            # session token on the kiosk endpoints costs nothing and ends the
            # attack without requiring anyone to sign in.
            if (kind == CRED_SESSION_TOKEN and path in KIOSK_ALLOWED_PATHS
                    and path not in DASHBOARD_KIOSK_PATHS):
                return self._verdict(f, "legacy_scope", "R-SCOPE-SESSION",
                                     f"a session token may not call the kiosk endpoint {path}",
                                     403)

        # --- rate limiting ---------------------------------------------------
        if not f.is_off("rate_limit"):
            ip = self.client_ip(request) or "-"
            bucket = None
            if path in ("/api/auth/login", "/api/auth/verify"):
                bucket = "auth"
            elif path == "/api/session":
                bucket = "session"
            elif path == "/api/status":
                bucket = "status"
            elif path in SENSITIVE_READ_PATHS:
                bucket = "heavy"
            if bucket:
                limit, window = RATE_LIMITS[bucket]
                if not self.rate.check(bucket, ip, limit, window):
                    return self._verdict(f, "rate_limit", f"R-RATE-{bucket}",
                                         f"rate limit {limit}/{window}s exceeded", 429)

        # --- /api/session and /dashboard need a supervisor -------------------
        # /login and the auth endpoints must stay reachable or there is no way
        # back in (independent review, finding 5: session_auth=enforce locked the
        # dashboard with no sign-in UI in existence).
        if path in ("/api/session", "/dashboard") and not f.is_off("session_auth"):
            if kind != CRED_SUPERVISOR:
                # 302 for the HTML page so a browser lands on the form; 401 for
                # the XHR so the dashboard JS can react.
                status = 302 if path == "/dashboard" else 401
                return self._verdict(f, "session_auth", "R-SESSION",
                                     "supervisor sign-in required", status)

        return Decision()

    @staticmethod
    def _verdict(f, flag_name, rule_id, reason, status) -> Decision:
        if f.is_enforce(flag_name):
            return Decision(False, "block", rule_id, reason, status)
        return Decision(True, "would_block", rule_id, reason, status)

    # --------------------------------------------------------- device binding
    def check_device_binding(self, device: dict | None, claimed_user: str | None,
                             claimed_host: str | None, source_ip: str | None,
                             status: str | None = None):
        """Log-only in shadow; in enforce a mismatch is rejected.

        A request with NO device token is untouched — that is the legacy path and
        it must keep working (fail-safe rule).

        EMERGENCY is never blocked by either check below -- a real emergency
        getting silently rejected is strictly worse than an unflagged spoof
        attempt. The anomaly is still logged either way, so a bogus EMERGENCY
        remains visible to investigate; it is just never allowed to swallow a
        real one.
        """
        if not device or self.flags.is_off("device_binding"):
            return Decision()
        is_emergency = (status == "EMERGENCY")
        mismatch = []
        if claimed_host and device.get("hostname") and \
                claimed_host.lower() != device["hostname"].lower():
            mismatch.append(f"hostname claimed={claimed_host} bound={device['hostname']}")
        bound_user = device.get("bound_username")
        if bound_user and claimed_user and bound_user.lower() != claimed_user.lower():
            mismatch.append(f"username claimed={claimed_user} bound={bound_user}")
        if mismatch:
            detail = "; ".join(mismatch)
            self.store.anomaly("device_binding_mismatch", severity="warning",
                               username=claimed_user, hostname=claimed_host,
                               device_id=device.get("device_id"), source_ip=source_ip,
                               detail=detail)
            if is_emergency:
                return Decision()
            return self._verdict(self.flags, "device_binding", "R-DEVBIND", detail, 403)

        # HOST ALLOW-LIST: beyond "is this device consistent with itself", is the
        # OS-asserted user (from the broker, never from the request body) someone
        # this computer has ever actually been used by? Built entirely from
        # sec_user_hosts (real history, legacy kiosks included), filtered to real
        # active agents only (see store.known_users_for_host) so a provisioning
        # or admin account's first contact with a brand-new host can never lock
        # out the real agent -- a host with NO (agent) history yet is left alone,
        # so a genuinely new machine's first legitimate use is never blocked.
        # Device-token path only, same fail-safe rule as above: legacy kiosks
        # never send a device token, so this never touches the 60 old kiosks.
        if claimed_user and claimed_host:
            known = self.store.known_users_for_host(claimed_host)
            if known and claimed_user.lower() not in known:
                detail = f"user {claimed_user} not on record for host {claimed_host}"
                self.store.anomaly("host_user_not_allowed", severity="warning",
                                   username=claimed_user, hostname=claimed_host,
                                   device_id=device.get("device_id"), source_ip=source_ip,
                                   detail=detail)
                if is_emergency:
                    return Decision()
                return self._verdict(self.flags, "device_binding", "R-HOSTALLOW", detail, 403)
        return Decision()

    # ------------------------------------------------------------- anomalies
    def check_status_anomalies(self, *, username: str, hostname: str, status: str,
                               device: dict | None, source_ip: str | None,
                               agent_known: bool):
        """Log-only. Never blocks — an anomaly is evidence, not grounds to reject
        an agent's shift event."""
        if self.flags.is_off("anomaly_detection"):
            return
        try:
            if not agent_known:
                self.store.anomaly("unknown_username", severity="warning",
                                   username=username, hostname=hostname,
                                   device_id=device and device.get("device_id"),
                                   source_ip=source_ip,
                                   detail="no active agents row for this username")

            if username and hostname and hostname != "MANUAL":
                if not self.store.is_known_user_host(username, hostname):
                    self.store.anomaly("new_host_for_user", severity="warning",
                                       username=username, hostname=hostname,
                                       device_id=device and device.get("device_id"),
                                       source_ip=source_ip,
                                       detail="first time this username is seen on this host")
                # Only a real agent's first contact with a host may become that
                # host's recorded "owner" for R-HOSTALLOW. A provisioning/admin
                # account (agent_known=False) making the first call on a brand
                # new host must never be written here -- that used to poison
                # sec_user_hosts and permanently lock out the real agent.
                if agent_known:
                    self.store.remember_user_host(username, hostname)

            if status == "ON_SHIFT" and username:
                others = [h for h in self.store.open_sessions_for(username)
                          if h and h != hostname and h != "MANUAL"]
                if others:
                    self.store.anomaly("concurrent_session", severity="warning",
                                       username=username, hostname=hostname,
                                       device_id=device and device.get("device_id"),
                                       source_ip=source_ip,
                                       detail=f"already open on: {', '.join(sorted(set(others)))}")
        except Exception as exc:
            self._log.warning("anomaly check failed: %s", exc)
