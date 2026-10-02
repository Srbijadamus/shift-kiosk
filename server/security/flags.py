"""
security.flags — one flag per change, three modes, switchable without a code change.

MODES
    off      nothing happens at all (the escape hatch)
    shadow   the rule is evaluated, NOTHING is blocked, a `would_block` row is
             written to sec_observation_log
    enforce  the rule is evaluated and violations are denied

Flags live in server_config.ini under [Security]. configparser reads the file at
process start (server.py:29-30), so a change needs a restart of the
`ShiftKioskServer` scheduled task — seconds, not a downtime window. A reload
endpoint is deliberately NOT provided: a config reload path that can be reached
over HTTP is a way to turn security off remotely.

DEFAULT MODES — the rule the owner set:
  * ENFORCE only where the call inventory AND the replay harness prove the six
    kiosk endpoints cannot be affected.
  * SHADOW for anything that touches those six endpoints, Pulse's own calls, or
    supervisor sign-in.
The call inventory (documentation/KIOSK_SECURITY_SOLUTION.md section 2) shows the
installed client only ever calls: /api/status, /health, /api/agent-lookup,
/api/today-holiday, /api/agent-location-options, /api/shift-status — verified
across 7 client copies on disk and 25 commits of git history.
"""

from __future__ import annotations

OFF = "off"
SHADOW = "shadow"
ENFORCE = "enforce"
_VALID = (OFF, SHADOW, ENFORCE)


class Flag:
    __slots__ = ("name", "default", "description", "blocks_kiosk_risk")

    def __init__(self, name: str, default: str, description: str, blocks_kiosk_risk: bool):
        self.name = name
        self.default = default
        self.description = description
        self.blocks_kiosk_risk = blocks_kiosk_risk


# The registry IS the documentation of what can be switched.
REGISTRY: dict[str, Flag] = {f.name: f for f in [
    # ---- ENFORCE by default: proven not to touch the six kiosk endpoints ----
    Flag("docs_disabled", ENFORCE,
         "Disable /openapi.json, /docs and /redoc. No kiosk build ever fetches them.",
         False),
    Flag("legacy_scope", ENFORCE,
         "The legacy kiosk credential may call ONLY the six endpoints it is proven to use. "
         "Everything else (history, audit-log, stats, summary, exports, import-agents, "
         "wic-centers writes, manual actions, emergency ack, worked-report, logout-audit) "
         "is denied to it.",
         False),
    Flag("key_in_query", ENFORCE,
         "Reject the MASTER key in the ?token= query parameter. Session tokens stay allowed "
         "there because nine dashboard download buttons use window.open with ?token= "
         "(server.py:2999,3009,3016,3066,3136,3144,3392,3400,3560). No kiosk build uses the "
         "query form at all (main_kiosk.py:389,417,451,706,821 are header-only).",
         False),
    Flag("anon_identifiers", ENFORCE,
         "Strip employee_id, primary_kid, secondary_kid, infosys_email and eon_email from "
         "responses to UNAUTHENTICATED callers of /api/agents, /api/attendance and /ws. "
         "These are Pulse login credentials (AuthService.cs:63-86).",
         False),

    # REMOVED 2026-10-02: `kiosk_min_data` was declared here and had NO
    # implementation in any mode - a flag that did nothing. It was meant to scope
    # /api/agent-lookup, /api/shift-status and /api/agent-location-options to the
    # caller's own record. It is not reinstated, because it can only be enforced
    # where the identity is already trustworthy:
    #   * legacy kiosk: the only binding available is hostname -> username, and
    #     the hostname is client-supplied exactly like the username, so scoping on
    #     it would stop nobody and would break any kiosk whose hostname changed.
    #   * new client: the SYSTEM broker ALREADY scopes these calls - it overwrites
    #     `username` with the OS-derived caller (kiosk-ng/broker.py, the "get"
    #     branch) and refuses any path outside the kiosk set. A server flag would
    #     be a second, weaker copy of a control that already exists.
    # If it is ever needed server-side, it belongs behind device binding, not
    # beside it.

    # ---- SHADOW by default: can touch kiosks, Pulse, or sign-in -------------
    Flag("session_auth", SHADOW,
         "GET /api/session and GET /dashboard require a supervisor session. "
         "SHADOW until the owner confirms sign-in works.",
         False),
    Flag("supervisor_auth", SHADOW,
         "Supervisor authentication (password + TOTP) gates dashboard writes and Pulse. "
         "SHADOW until the owner confirms sign-in works. This is the lockout guard.",
         False),
    Flag("device_binding", SHADOW,
         "A request carrying a device token must match the device's bound hostname/username.",
         True),
    Flag("rate_limit", SHADOW,
         "Per-source rate limiting on authentication and heavy endpoints.",
         True),
    Flag("anomaly_detection", SHADOW,
         "Log-only anomaly detection. ENFORCE is intentionally not implemented for this flag: "
         "an anomaly is evidence, never grounds to reject an agent's shift event.",
         True),
]}


class Flags:
    """Reads [Security] from the already-parsed configparser object."""

    def __init__(self, cfg, section: str = "Security"):
        self._values: dict[str, str] = {}
        self._warnings: list[str] = []
        has = cfg.has_section(section) if hasattr(cfg, "has_section") else False
        for name, flag in REGISTRY.items():
            raw = (cfg.get(section, name, fallback=flag.default) if has else flag.default)
            mode = str(raw).strip().lower()
            if mode not in _VALID:
                self._warnings.append(
                    f"[Security] {name}={raw!r} is not one of {_VALID}; falling back to "
                    f"{flag.default!r}")
                mode = flag.default
            if mode == ENFORCE and name == "anomaly_detection":
                # Guard rail: anomaly detection must never block.
                self._warnings.append(
                    "[Security] anomaly_detection=enforce is not supported (log-only by "
                    "design); treating it as shadow")
                mode = SHADOW
            self._values[name] = mode

    # -- queries -----------------------------------------------------------
    def mode(self, name: str) -> str:
        return self._values.get(name, REGISTRY[name].default if name in REGISTRY else OFF)

    def is_off(self, name: str) -> bool:
        return self.mode(name) == OFF

    def is_shadow(self, name: str) -> bool:
        return self.mode(name) == SHADOW

    def is_enforce(self, name: str) -> bool:
        return self.mode(name) == ENFORCE

    def active(self, name: str) -> bool:
        """True when the rule should be evaluated at all (shadow or enforce)."""
        return self.mode(name) in (SHADOW, ENFORCE)

    @property
    def warnings(self) -> list[str]:
        return list(self._warnings)

    def as_dict(self) -> dict[str, str]:
        return dict(self._values)

    def summary(self) -> str:
        return ", ".join(f"{k}={v}" for k, v in sorted(self._values.items()))


def config_template() -> str:
    """The [Security] block to paste into server_config.ini, with defaults."""
    lines = ["[Security]",
             "; mode = off | shadow | enforce   (see documentation/KIOSK_HARDENING_DEPLOY_NOTE.md)"]
    for name, flag in REGISTRY.items():
        lines.append(f"; {flag.description}")
        lines.append(f"{name} = {flag.default}")
        lines.append("")
    return "\n".join(lines)
