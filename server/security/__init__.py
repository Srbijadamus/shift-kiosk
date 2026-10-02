"""
security — ShiftKiosk hardening layer.

Integration contract with server.py is deliberately tiny (five touch points, see
documentation/KIOSK_HARDENING_DEPLOY_NOTE.md section "Server diff"):

    1.  import security
    2.  SEC = security.install(app, cfg=cfg, get_conn=get_conn,
                               api_key=API_KEY,
                               verify_session_token=_verify_session_token, log=log)
    3.  three response scrubs  -> SEC.scrub_for(request, rows)
    4.  /api/status enrichment -> SEC.on_status(...)
    5.  manual actions         -> SEC.actor_for(request, payload.performed_by)

Everything else (middleware, observation log, rate limiting, supervisor routes)
is wired by install().
"""

from __future__ import annotations

from .accounts import AccountService, AuthError, VALID_ROLES
from .core import (CRED_DEVICE_TOKEN, CRED_LEGACY_KEY, CRED_NONE, CRED_SESSION_TOKEN,
                   CRED_SUPERVISOR, CRED_UNKNOWN, IDENTIFIER_FIELDS,
                   KIOSK_ALLOWED_PATHS, SENSITIVE_READ_PATHS, SecurityLayer,
                   scrub_rows)
from .flags import ENFORCE, OFF, SHADOW, Flags, REGISTRY, config_template
from .store import SecurityStore

__all__ = ["install", "SecurityLayer", "AuthError", "VALID_ROLES", "config_template",
           "REGISTRY", "OFF", "SHADOW", "ENFORCE", "scrub_rows", "IDENTIFIER_FIELDS",
           "KIOSK_ALLOWED_PATHS"]

SESSION_COOKIE = "sk_sup"


# NOTE: these models MUST stay at module level. With
# `from __future__ import annotations` every hint is a string, and FastAPI
# resolves it against the module globals -- a class defined inside a function is
# invisible there and the parameter silently degrades to a query parameter
# (HTTP 422 "missing query.body"). Caught by tests/test_auth_and_devices.py.
try:
    # Module-level imports for the same reason as the models below: FastAPI
    # resolves string annotations against MODULE globals.
    from fastapi import Request
    from fastapi.responses import JSONResponse, PlainTextResponse
    from pydantic import BaseModel as _BaseModel

    class LoginBody(_BaseModel):
        username: str
        password: str
        totp: "str | None" = None
        recovery_code: "str | None" = None

    class ChangePwdBody(_BaseModel):
        username: str
        old_password: str
        new_password: str
except Exception:  # fastapi/pydantic absent (unit tests of crypto only)
    Request = JSONResponse = PlainTextResponse = None
    LoginBody = ChangePwdBody = None


class _Facade:
    """What server.py holds. Thin wrappers so the server never imports internals."""

    def __init__(self, layer: SecurityLayer, store: SecurityStore,
                 accounts: AccountService, log):
        self.layer = layer
        self.store = store
        self.accounts = accounts
        self.flags = layer.flags
        self._log = log

    # -- used by the three anonymous endpoints -----------------------------
    def scrub_for(self, request, rows):
        """Strip Pulse-login identifiers unless the caller is authenticated.

        A supervisor session or a device token keeps the full payload; an
        anonymous caller does not. In shadow the rows are returned untouched and
        a would_block row is written, so nothing can break silently.
        """
        f = self.flags
        if f.is_off("anon_identifiers"):
            return rows
        kind = getattr(getattr(request, "state", None), "sec_kind", CRED_NONE)
        if kind in (CRED_SUPERVISOR, CRED_DEVICE_TOKEN):
            return rows
        if f.is_enforce("anon_identifiers"):
            return scrub_rows(rows)
        self.store.record(credential_type=kind, method=request.method,
                          path=request.url.path,
                          source_ip=SecurityLayer.client_ip(request),
                          decision="would_block", rule_id="R-ANONID",
                          reason="identifiers would be stripped for this caller")
        return rows

    def scrub_always(self, rows):
        """For the WebSocket, which has no per-message credential."""
        if self.flags.is_off("anon_identifiers"):
            return rows
        if self.flags.is_enforce("anon_identifiers"):
            return scrub_rows(rows)
        return rows

    # -- used by /api/status -----------------------------------------------
    def on_status(self, request, payload_dict: dict, *, agent_known: bool):
        """Returns (client_version, device_id) to persist, and runs the log-only
        anomaly checks. Never raises, never blocks."""
        try:
            kind = getattr(request.state, "sec_kind", CRED_NONE)
            device = getattr(request.state, "sec_device", None)
            ip = SecurityLayer.client_ip(request)
            username = payload_dict.get("agent_username")
            hostname = payload_dict.get("agent_hostname")
            self.layer.check_status_anomalies(
                username=username, hostname=hostname,
                status=payload_dict.get("status"), device=device, source_ip=ip,
                agent_known=agent_known)
            # Feed the kiosk inventory. The hostname and client_version of a
            # LEGACY kiosk only ever appear in the /api/status body, never in a
            # header, so the middleware cannot see them -- this is the only place
            # the registry can learn which kiosks still use the legacy path.
            self.store.record(credential_type=kind, method="POST", path="/api/status",
                              source_ip=ip, hostname=hostname,
                              agent_username=username,
                              client_version=payload_dict.get("client_version"),
                              device_id=device.get("device_id") if device else None,
                              decision="allow", rule_id="R-INVENTORY")
            return (payload_dict.get("client_version"),
                    device.get("device_id") if device else None, ip)
        except Exception as exc:
            self._log.warning("on_status failed: %s", exc)
            return (payload_dict.get("client_version"), None, None)

    # -- used by the manual actions ----------------------------------------
    def actor_for(self, request, claimed: str | None):
        """Server-observed actor for manual-checkin / manual-logout / ack.

        Returns (performed_by, actor_account, actor_role, actor_ip).
        `performed_by` keeps its old meaning for compatibility
        (db_get_audit_log reads it, server.py:490-496) but is filled FROM THE
        SESSION once a supervisor is authenticated.
        """
        sess = getattr(request.state, "sec_session", None)
        ip = SecurityLayer.client_ip(request)
        if sess:
            return (sess.get("display_name") or sess["username"],
                    sess["username"], sess["role"], ip)
        return (claimed, None, None, ip)


def install(app, *, cfg, get_conn, api_key: str, verify_session_token, log):
    """Wire the security layer into an existing FastAPI app."""
    flags = Flags(cfg)
    for w in flags.warnings:
        log.warning("security config: %s", w)

    store = SecurityStore(get_conn, log)
    accounts = AccountService(get_conn, store, log)
    layer = SecurityLayer(api_key=api_key, verify_session_token=verify_session_token,
                          flags=flags, store=store, accounts=accounts, log=log)
    facade = _Facade(layer, store, accounts, log)

    store.start()
    store.load_user_hosts()
    log.info("security layer active | flags: %s", flags.summary())

    @app.on_event("shutdown")
    def _sec_shutdown():
        # Drain the observation buffer on a clean shutdown so a service restart
        # never loses the kiosk inventory (the legacy-retirement criterion).
        try:
            store.stop()
            log.info("security: observation buffer drained on shutdown")
        except Exception as exc:
            log.warning("security: shutdown flush failed: %s", exc)

    # ---------------------------------------------------------------- middleware
    @app.middleware("http")
    async def _security_middleware(request: Request, call_next):
        kind, device, session = CRED_NONE, None, None
        try:
            kind, device, session = layer.classify(request)
        except Exception as exc:
            log.warning("classify failed: %s", exc)
        request.state.sec_kind = kind
        request.state.sec_device = device
        request.state.sec_session = session

        ip = SecurityLayer.client_ip(request)
        hostname = (device or {}).get("hostname")
        verdict = None
        try:
            verdict = layer.evaluate(request, kind)
        except Exception as exc:
            log.warning("evaluate failed (allowing): %s", exc)
            verdict = None

        if verdict is not None and not verdict.allowed:
            store.record(credential_type=kind, method=request.method,
                         path=request.url.path, source_ip=ip, hostname=hostname,
                         device_id=(device or {}).get("device_id"),
                         status_code=verdict.status_code, decision="block",
                         rule_id=verdict.rule_id, reason=verdict.reason)
            if verdict.status_code == 404:
                return PlainTextResponse("Not Found", status_code=404)
            return JSONResponse({"detail": verdict.reason or "Forbidden"},
                                status_code=verdict.status_code or 403)

        response = await call_next(request)

        decision = "allow"
        rule_id = reason = None
        if verdict is not None and verdict.decision == "would_block":
            decision, rule_id, reason = "would_block", verdict.rule_id, verdict.reason
        elif request.url.path in SENSITIVE_READ_PATHS:
            decision, rule_id = "allow", "R-SENSITIVE-READ"

        store.record(credential_type=kind, method=request.method,
                     path=request.url.path, source_ip=ip, hostname=hostname,
                     device_id=(device or {}).get("device_id"),
                     status_code=getattr(response, "status_code", None),
                     decision=decision, rule_id=rule_id, reason=reason)
        return response

    # ------------------------------------------------------- supervisor routes
    _mount_auth_routes(app, facade, log)
    return facade


def _mount_auth_routes(app, facade, log):
    accounts = facade.accounts
    store = facade.store

    @app.post("/api/auth/login")
    async def sup_login(body: LoginBody, request: Request):
        ip = SecurityLayer.client_ip(request)
        try:
            acct = accounts.authenticate(body.username, body.password, body.totp,
                                         source_ip=ip, recovery_code=body.recovery_code)
        except AuthError as exc:
            # Generic message on purpose; the reason is in sec_auth_events.
            return JSONResponse({"error": str(exc)}, status_code=401)
        sid = accounts.create_session(acct, ip)
        resp = JSONResponse({"username": acct["username"], "role": acct["role"],
                             "display_name": acct["display_name"],
                             "must_change_password": acct["must_change_pwd"]})
        # Secure=False would break http://localhost; SameAsRequest semantics are
        # achieved by only setting Secure when the request arrived over https.
        resp.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax",
                        secure=(request.url.scheme == "https"), max_age=8 * 3600,
                        path="/")
        return resp

    @app.post("/api/auth/logout")
    async def sup_logout(request: Request):
        sid = request.cookies.get(SESSION_COOKIE)
        if sid:
            accounts.revoke_session(sid, source_ip=SecurityLayer.client_ip(request))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @app.get("/api/auth/me")
    async def sup_me(request: Request):
        sess = getattr(request.state, "sec_session", None)
        if not sess:
            return JSONResponse({"error": "not authenticated"}, status_code=401)
        return sess

    @app.post("/api/auth/change-password")
    async def sup_change_pwd(body: ChangePwdBody, request: Request):
        try:
            accounts.change_password(body.username, body.old_password, body.new_password)
        except AuthError:
            return JSONResponse({"error": "Invalid credentials"}, status_code=401)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return {"ok": True}

    @app.post("/api/auth/verify")
    async def sup_verify(body: LoginBody, request: Request):
        """Called server-to-server by Pulse (Backend/Services/SupervisorAuthClient.cs).

        Pulse does NOT re-implement password or TOTP verification; it delegates
        here and then issues its own gsd_auth cookie exactly as before.
        """
        ip = SecurityLayer.client_ip(request)
        try:
            acct = accounts.authenticate(body.username, body.password, body.totp,
                                         source_ip=ip, recovery_code=body.recovery_code)
        except AuthError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        return {"username": acct["username"], "role": acct["role"],
                "display_name": acct["display_name"], "kid": acct["kid"],
                "team_leader": acct["team_leader"],
                "must_change_password": acct["must_change_pwd"]}

    @app.get("/api/security/flags")
    async def sec_flags(request: Request):
        sess = getattr(request.state, "sec_session", None)
        if not sess or sess.get("role") != "DEV":
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return {"flags": facade.flags.as_dict(),
                "dropped_observation_rows": store.dropped_rows,
                "flush_failures": store.flush_failures}

    log.info("security: supervisor auth routes mounted "
             "(/api/auth/login, /logout, /me, /change-password, /verify)")
