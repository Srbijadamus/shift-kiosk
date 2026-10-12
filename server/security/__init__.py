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

# Credit line on the /login page. That page is English-only by design (no language
# selector), so it carries the English sentence; the dashboard serves EN and DE.
LOGIN_CREDIT = "Developed by Nebojsa Stojnic — with the selfless support of Ion Ciuceanu — sponsored by Sankar."

LOGIN_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ShiftKiosk - Supervisor sign in</title>
<style>
  :root{color-scheme:dark}
  *{box-sizing:border-box}
  body{margin:0;min-height:100vh;display:grid;place-items:center;
       background:#0f1115;color:#e6e8ec;
       font:14px/1.5 "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif}
  form{width:340px;background:#171a21;border:1px solid #262b35;border-radius:10px;padding:26px}
  h1{margin:0 0 4px;font-size:17px;font-weight:600}
  p.sub{margin:0 0 20px;color:#8b93a3;font-size:12px}
  label{display:block;margin:14px 0 5px;font-size:12px;color:#aab2c0}
  input{width:100%;padding:9px 10px;border-radius:6px;border:1px solid #2d3342;
        background:#0f1115;color:#e6e8ec;font-size:14px;font-family:inherit}
  input:focus{outline:none;border-color:#4b7bec}
  button{width:100%;margin-top:20px;padding:10px;border:0;border-radius:6px;
         background:#4b7bec;color:#fff;font-size:14px;font-weight:600;cursor:pointer}
  button:disabled{opacity:.55;cursor:default}
  .err{margin-top:14px;padding:9px 10px;border-radius:6px;background:#2a1618;
       border:1px solid #5b2a2f;color:#ff9aa2;font-size:12px;display:none}
  .hint{margin-top:16px;color:#6c7486;font-size:11px;line-height:1.6}
  code{background:#0f1115;padding:1px 4px;border-radius:3px;color:#8b93a3}
  .credit{margin-top:18px;text-align:center;color:#6c7486;font-size:11px}
</style></head><body>
<form id="f" autocomplete="off">
  <h1>Supervisor sign in</h1>
  <p class="sub">Team Lead, RTM and Developer only. Agents never sign in.</p>
  <label for="u">Username</label><input id="u" name="u" autocomplete="username" autofocus required>
  <label for="p">Password</label><input id="p" name="p" type="password" autocomplete="current-password" required>
  <label for="t">Authenticator code</label><input id="t" name="t" inputmode="numeric" pattern="[0-9]*" maxlength="6" placeholder="6 digits">
  <label for="r">or recovery code</label><input id="r" name="r" placeholder="xxxxx-xxxxx-xxxxx">
  <button id="b" type="submit">Sign in</button>
  <div class="err" id="e"></div>
  <div class="hint">Locked out? Set <code>session_auth = off</code> and
    <code>supervisor_auth = off</code> in <code>server_config.ini</code> and restart
    the <code>ShiftKioskServer</code> task. See BREAKGLASS.txt.</div>
  <p class="credit">__CREDIT__</p>
</form>
<script>
const f=document.getElementById('f'),e=document.getElementById('e'),b=document.getElementById('b');
f.onsubmit=async ev=>{
  ev.preventDefault(); e.style.display='none'; b.disabled=true; b.textContent='Signing in...';
  try{
    const body={username:f.u.value.trim(),password:f.p.value};
    if(f.t.value.trim()) body.totp=f.t.value.trim();
    if(f.r.value.trim()) body.recovery_code=f.r.value.trim();
    const r=await fetch('/api/auth/login',{method:'POST',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const d=await r.json().catch(()=>({}));
    if(r.ok){
      if(d.must_change_password){
        e.style.display='block';
        e.textContent='Signed in. Your initial password must still be changed - ask the administrator to run account reset-password, or use /api/auth/change-password.';
      }
      location.href='__NEXT__'; return;
    }
    e.textContent=d.error||('Sign-in failed ('+r.status+')');
  }catch(err){ e.textContent='Server unreachable: '+err; }
  e.style.display='block'; b.disabled=false; b.textContent='Sign in';
};
</script></body></html>"""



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

        CRED_SESSION_TOKEN is deliberately NOT exempt (independent review,
        finding 4). Until session_auth=enforce, anyone can mint a session token
        at /api/session, so exempting it would hand the identifiers straight back
        to an anonymous caller and make anon_identifiers pointless. The
        consequence is visible and small: while session_auth is still shadow, the
        dashboard's Agents tab shows a dash in the Employee-ID and Windows-user
        columns (the JS renders "-" rather than the literal "undefined"). Both
        columns come back in full the moment session_auth=enforce, because the
        dashboard then carries a supervisor cookie and classifies as
        CRED_SUPERVISOR.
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

    # -- Team-Lead scoping --------------------------------------------------
    def tl_of(self, request):
        """The team_leader a TEAM_LEAD session is restricted to, else None.

        RTM and DEV are unrestricted by design (documentation/auth_rbac.md).
        An unauthenticated caller is NOT restricted here either - it is handled
        by the other flags; adding a filter would wrongly imply this is an
        authorization boundary for anonymous callers.
        """
        sess = getattr(getattr(request, "state", None), "sec_session", None)
        if not sess or sess.get("role") != "TEAM_LEAD":
            return None
        return sess.get("team_leader")

    def tl_filter(self, request, rows, *, user_key="agent_username",
                  id_key="agent_id", team_key="team_leader"):
        """Drop rows outside a TEAM_LEAD's own team.

        Resolution order per row: an explicit team field, then the username, then
        the agent id. A row that cannot be resolved at all is DROPPED, not kept -
        for a scoping rule, failing closed is the safe direction, and the only
        rows that cannot be resolved are ones with no agent behind them.
        """
        tl = self.tl_of(request)
        if tl is None or not rows:
            return rows
        by_user, by_id = self.store.agent_teams()
        out = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            team = r.get(team_key)
            if team is None:
                u = r.get(user_key)
                if u:
                    team = by_user.get(str(u).lower())
            if team is None:
                i = r.get(id_key)
                if i is not None:
                    team = by_id.get(i)
            if team == tl:
                out.append(r)
        return out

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
            # Independent review, finding 7: this middleware is OUTSIDE
            # CORSMiddleware (Starlette's add_middleware inserts at index 0 and
            # we are added last), so a short-circuit here never passes through
            # CORS. Without these headers a browser sees an opaque CORS failure
            # instead of the real 401/403/404/429, which is the worst possible
            # thing to debug. Mirror what CORSMiddleware would have added.
            _cors = {}
            _origin = request.headers.get("origin")
            if _origin:
                _cors["Access-Control-Allow-Origin"] = _origin
                _cors["Vary"] = "Origin"
            if verdict.status_code == 302:
                from fastapi.responses import RedirectResponse
                return RedirectResponse("/login?next=" + request.url.path, status_code=302)
            if verdict.status_code == 404:
                return PlainTextResponse("Not Found", status_code=404, headers=_cors)
            return JSONResponse({"detail": verdict.reason or "Forbidden"},
                                status_code=verdict.status_code or 403, headers=_cors)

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

    @app.get("/login")
    async def sup_login_page(next: str = "/dashboard"):
        """Minimal sign-in form for the supervisor dashboard.

        It exists because session_auth=enforce otherwise locks the dashboard with
        no way in from a browser (independent review, finding 5). Deliberately
        tiny and dependency-free: it posts to /api/auth/login, which sets the
        HttpOnly cookie, then follows `next`.
        """
        from fastapi.responses import HTMLResponse as _H
        safe_next = next if next.startswith("/") and not next.startswith("//") else "/dashboard"
        return _H(LOGIN_HTML.replace("__NEXT__", safe_next).replace("__CREDIT__", LOGIN_CREDIT))

    log.info("security: supervisor auth routes mounted "
             "(/login, /api/auth/login, /logout, /me, /change-password, /verify)")
