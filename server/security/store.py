"""
security.store — all database access for the security layer.

PERFORMANCE CONTRACT (owner constraint: no noticeable extra load, /api/status
latency must not grow noticeably):

  * Observation log:   per request = ONE deque.append() of a tuple. No I/O, no
                       lock contention beyond a cheap deque (thread-safe append).
                       A daemon thread flushes with executemany every
                       `flush_interval` seconds (default 5) or when the buffer
                       exceeds `flush_threshold` rows (default 500).
  * Kiosk registry:    aggregated in memory per (hostname, credential_type) and
                       written by the same flusher as a MERGE on the unique
                       index UX_sec_registry_host_cred — one indexed row touch,
                       no scan, no join.
  * Device lookup:     in-memory dict keyed by token hash with a TTL
                       (default 60 s). Steady state = zero DB reads per request.
  * user/host map:     in-memory set, seeded once at start from sec_user_hosts.

  If the database is unavailable the buffer is bounded (`max_buffer`, default
  20 000 rows) and the OLDEST rows are dropped. Losing observation rows must
  never break a kiosk request — that is the fail-safe rule.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Time zone (fix 2026-10-12): status_log.agent_timestamp is the kiosk's
# Europe/Berlin wall clock, while this SQL Server instance runs on a UTC clock,
# so SYSDATETIME() is UTC. Comparing the two directly shifted "shifts started in
# the last N minutes" by the Berlin offset (+2 h CEST), so the concurrent-session
# check looked at a window that was two hours off. This is the same expression
# server.py uses (BERLIN_NOW_SQL); the stored rows stay untouched.
BERLIN_NOW_SQL = ("CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC' "
                  "AT TIME ZONE 'W. Europe Standard Time' AS datetime2)")


class SecurityStore:
    def __init__(self, get_conn, log, *, flush_interval: float = 5.0,
                 flush_threshold: int = 500, max_buffer: int = 20_000,
                 device_cache_ttl: float = 60.0):
        self._get_conn = get_conn
        self._log = log
        self._flush_interval = flush_interval
        self._flush_threshold = flush_threshold
        self._device_cache_ttl = device_cache_ttl

        self._obs: deque = deque(maxlen=max_buffer)
        # Deferred side effects (anomaly rows, user/host upserts, device touches).
        # Independent review, finding 8: these used to open a NEW DB CONNECTION
        # and commit SYNCHRONOUSLY on the /api/status request thread, which broke
        # the "one deque append per request" contract this class promises. They
        # are now queued and written by the same background flusher.
        self._side: deque = deque(maxlen=max_buffer)
        self._registry: dict[tuple[str, str], dict] = {}
        self._registry_lock = threading.Lock()

        self._device_cache: dict[str, tuple[float, dict | None]] = {}
        self._device_lock = threading.Lock()

        self._user_hosts: set[tuple[str, str]] = set()
        self._user_hosts_loaded = False

        # username -> team_leader and agent_id -> team_leader, for Team-Lead
        # scoping. Refreshed on a TTL so a reassignment takes effect without a
        # restart; a miss costs one indexed query, not a per-request join.
        self._teams_by_user: dict[str, str] = {}
        self._teams_by_id: dict[int, str] = {}
        self._teams_loaded_at = 0.0
        self._teams_ttl = 300.0

        # Real, currently-active agent usernames (agents.active=1). Used to
        # keep the host allow-list (R-HOSTALLOW) honest: a non-agent account
        # (provisioning/admin login) must never count as a host's "owner",
        # otherwise its first-contact TOFU write permanently locks out the
        # real agent on that host. Same cheap TTL-cache pattern as agent_teams().
        self._active_agents: set[str] = set()
        self._active_agents_loaded_at = 0.0
        self._active_agents_ttl = 300.0

        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.dropped_rows = 0
        self.flush_failures = 0

    # ------------------------------------------------------------------ life
    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="sec-flusher", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0):
        """Graceful shutdown: drain the buffer so a service restart never loses
        the kiosk inventory or the observation trail."""
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        self.flush()

    def _run(self):
        while not self._stop.is_set():
            # Wake on the timer OR as soon as the buffer crosses the threshold.
            self._wake.wait(self._flush_interval)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self.flush()
            except Exception as exc:          # never let the thread die
                self.flush_failures += 1
                self._log.warning("sec flush failed: %s", exc)

    # ------------------------------------------------- observation log (hot)
    def record(self, *, credential_type: str, method: str, path: str,
               source_ip: str | None = None, hostname: str | None = None,
               agent_username: str | None = None, client_version: str | None = None,
               device_id: str | None = None, status_code: int | None = None,
               decision: str = "allow", rule_id: str | None = None,
               reason: str | None = None):
        """O(1). Called on every request. Must never raise."""
        try:
            before = len(self._obs)
            self._obs.append((
                _utcnow(), credential_type[:24], source_ip and source_ip[:64],
                hostname and hostname[:128], agent_username and agent_username[:128],
                client_version and client_version[:32], device_id and device_id[:64],
                method[:10], path[:256], status_code, decision[:16],
                rule_id and rule_id[:64], reason and reason[:256],
            ))
            if before == self._obs.maxlen:
                self.dropped_rows += 1

            if hostname:
                key = (hostname[:128], credential_type[:24])
                with self._registry_lock:
                    row = self._registry.get(key)
                    if row is None:
                        self._registry[key] = {"count": 1, "last_seen": _utcnow(),
                                               "client_version": client_version,
                                               "device_id": device_id, "ip": source_ip}
                    else:
                        row["count"] += 1
                        row["last_seen"] = _utcnow()
                        if client_version:
                            row["client_version"] = client_version
                        if device_id:
                            row["device_id"] = device_id
                        if source_ip:
                            row["ip"] = source_ip

            if len(self._obs) >= self._flush_threshold:
                # Never flush inline on the request thread — just nudge the
                # background flusher. Cost: one Event.set().
                self._wake.set()
        except Exception:
            pass

    def flush(self):
        rows = []
        while self._obs:
            try:
                rows.append(self._obs.popleft())
            except IndexError:
                break
        with self._registry_lock:
            registry, self._registry = self._registry, {}

        side = []
        while self._side:
            try:
                side.append(self._side.popleft())
            except IndexError:
                break

        if not rows and not registry and not side:
            return

        conn = None
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            if rows:
                cur.fast_executemany = True
                cur.executemany(
                    """INSERT INTO sec_observation_log
                       (ts, credential_type, source_ip, hostname, agent_username,
                        client_version, device_id, method, path, status_code,
                        decision, rule_id, reason)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
            for (hostname, cred), agg in registry.items():
                cur.execute(
                    """MERGE sec_kiosk_registry AS t
                       USING (SELECT ? AS hostname, ? AS credential_type) AS s
                         ON t.hostname = s.hostname AND t.credential_type = s.credential_type
                       WHEN MATCHED THEN UPDATE SET
                            last_seen = ?, request_count = t.request_count + ?,
                            client_version = COALESCE(?, t.client_version),
                            device_id = COALESCE(?, t.device_id),
                            last_source_ip = COALESCE(?, t.last_source_ip)
                       WHEN NOT MATCHED THEN INSERT
                            (hostname, credential_type, client_version, device_id,
                             last_source_ip, first_seen, last_seen, request_count)
                            VALUES (?,?,?,?,?,?,?,?);""",
                    hostname, cred,
                    agg["last_seen"], agg["count"], agg.get("client_version"),
                    agg.get("device_id"), agg.get("ip"),
                    hostname, cred, agg.get("client_version"), agg.get("device_id"),
                    agg.get("ip"), agg["last_seen"], agg["last_seen"], agg["count"])
            for kind, args in side:
                try:
                    if kind == "anomaly":
                        cur.execute(
                            """INSERT INTO sec_anomalies (kind, severity, username, hostname,
                                                          device_id, source_ip, detail)
                               VALUES (?,?,?,?,?,?,?)""", *args)
                    elif kind == "user_host":
                        cur.execute(
                            """MERGE sec_user_hosts AS t
                               USING (SELECT ? AS username, ? AS hostname) AS s
                                 ON t.username = s.username AND t.hostname = s.hostname
                               WHEN MATCHED THEN UPDATE SET last_seen = SYSUTCDATETIME(),
                                                            seen_count = t.seen_count + 1
                               WHEN NOT MATCHED THEN INSERT (username, hostname) VALUES (?, ?);""",
                            args[0], args[1], args[0], args[1])
                except Exception as exc:
                    self._log.warning("sec side-effect %s failed: %s", kind, exc)
            conn.commit()
        except Exception as exc:
            self.flush_failures += 1
            self._log.warning("sec flush error (%d obs rows, %d side effects lost): %s",
                              len(rows), len(side), exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    # ----------------------------------------------------------- auth events
    def auth_event(self, event: str, *, username: str | None = None,
                   role: str | None = None, source_ip: str | None = None,
                   detail: str | None = None):
        """Written synchronously — these are rare and must not be lost."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO sec_auth_events (event, username, role, source_ip, detail)
                   VALUES (?,?,?,?,?)""",
                event[:32], username and username[:64], role and role[:20],
                source_ip and source_ip[:64], detail and detail[:256])
            conn.commit()
            conn.close()
        except Exception as exc:
            self._log.warning("auth_event write failed (%s): %s", event, exc)

    # ------------------------------------------------------------- anomalies
    def anomaly(self, kind: str, *, severity: str = "info", username: str | None = None,
                hostname: str | None = None, device_id: str | None = None,
                source_ip: str | None = None, detail: str | None = None):
        """O(1). Queued, never written on the request thread."""
        try:
            self._side.append(("anomaly", (
                kind[:48], severity[:16], username and username[:128],
                hostname and hostname[:128], device_id and device_id[:64],
                source_ip and source_ip[:64], detail and detail[:512])))
            if len(self._side) >= 50:
                self._wake.set()
        except Exception:
            pass

    # --------------------------------------------------------- user/host map
    def load_user_hosts(self):
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute("SELECT username, hostname FROM sec_user_hosts")
            self._user_hosts = {(r[0], r[1]) for r in cur.fetchall()}
            conn.close()
            self._user_hosts_loaded = True
            self._log.info("sec: %d known user/host pairs loaded", len(self._user_hosts))
        except Exception as exc:
            self._log.warning("sec: could not load user/host map: %s", exc)

    def is_known_user_host(self, username: str, hostname: str) -> bool:
        return (username, hostname) in self._user_hosts

    def known_users_for_host(self, hostname: str) -> set[str]:
        """Lower-cased usernames ever recorded for `hostname` (legacy history
        included). Empty set means "no history yet" -- callers must treat that
        as unknown/unrestricted, never as a reject, so a brand-new host is
        never blocked on its first legitimate use.

        Filtered to real active agents only (agents.active=1): a provisioning
        or admin account that happened to make the first call on a brand-new
        host must never count as that host's "owner" -- otherwise the real
        agent is locked out forever. This also retroactively neutralizes any
        row already poisoned by such an account, with no data migration."""
        if not hostname:
            return set()
        raw = {u.lower() for (u, h) in self._user_hosts if h == hostname}
        if not raw:
            return raw
        agents = self.active_agent_usernames()
        filtered = raw & agents if agents else raw
        return filtered

    def active_agent_usernames(self) -> set[str]:
        """Lower-cased windows_username of every active agent. Cached for
        `_active_agents_ttl` seconds -- one indexed query, not a per-request
        join; a miss keeps the previous (possibly stale) set rather than
        failing open or closed."""
        now = time.time()
        if self._active_agents and now - self._active_agents_loaded_at < self._active_agents_ttl:
            return self._active_agents
        try:
            conn = self._get_conn(); cur = conn.cursor()
            cur.execute("SELECT windows_username FROM agents WHERE active=1")
            agents = {u.lower() for (u,) in cur.fetchall() if u}
            conn.close()
            self._active_agents = agents
            self._active_agents_loaded_at = now
            self._log.info("sec: active-agent map refreshed (%d agents)", len(agents))
        except Exception as exc:
            self._log.warning("sec: active-agent map refresh failed, keeping the old one: %s", exc)
        return self._active_agents

    def remember_user_host(self, username: str, hostname: str):
        """Trust-on-first-use. Adds to the in-memory set immediately and upserts."""
        if not username or not hostname:
            return
        if (username, hostname) in self._user_hosts:
            return
        # In-memory first so the next request already sees it as known, then
        # queued for persistence. Never a synchronous write (finding 8).
        self._user_hosts.add((username, hostname))
        try:
            self._side.append(("user_host", (username[:128], hostname[:128])))
            self._wake.set()
        except Exception:
            pass

    # ------------------------------------------------------------- devices
    def device_by_token_hash(self, token_hash: str) -> dict | None:
        """Cached lookup. Returns None for unknown OR revoked devices."""
        now = time.time()
        with self._device_lock:
            hit = self._device_cache.get(token_hash)
            if hit and hit[0] > now:
                return hit[1]
        row = None
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """SELECT device_id, hostname, bound_username, revoked_at
                   FROM sec_devices WHERE token_hash = ?""", token_hash)
            r = cur.fetchone()
            conn.close()
            if r and r[3] is None:
                row = {"device_id": r[0], "hostname": r[1], "bound_username": r[2]}
        except Exception as exc:
            self._log.warning("sec: device lookup failed: %s", exc)
            return None
        with self._device_lock:
            self._device_cache[token_hash] = (now + self._device_cache_ttl, row)
        return row

    def invalidate_device_cache(self):
        with self._device_lock:
            self._device_cache.clear()

    def touch_device(self, device_id: str, source_ip: str | None, username: str | None):
        """Batched out of the hot path by the caller — called at most once per
        flush interval per device via the registry, not per request."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """UPDATE sec_devices
                      SET last_seen = SYSUTCDATETIME(),
                          last_source_ip = COALESCE(?, last_source_ip),
                          bound_username = COALESCE(bound_username, ?)
                    WHERE device_id = ?""",
                source_ip and source_ip[:64], username and username[:128], device_id)
            conn.commit()
            conn.close()
        except Exception as exc:
            self._log.warning("sec: touch_device failed: %s", exc)

    # ------------------------------------------------------- team-lead scoping
    def agent_teams(self) -> tuple[dict, dict]:
        """(by_username, by_agent_id). Cached for `_teams_ttl` seconds."""
        now = time.time()
        if self._teams_by_user and now - self._teams_loaded_at < self._teams_ttl:
            return self._teams_by_user, self._teams_by_id
        try:
            conn = self._get_conn(); cur = conn.cursor()
            cur.execute("""SELECT id, windows_username, team_leader
                             FROM agents WHERE team_leader IS NOT NULL""")
            by_user, by_id = {}, {}
            for aid, uname, tl in cur.fetchall():
                if uname:
                    by_user[uname.lower()] = tl
                by_id[aid] = tl
            conn.close()
            self._teams_by_user, self._teams_by_id = by_user, by_id
            self._teams_loaded_at = now
            self._log.info("sec: team map refreshed (%d agents)", len(by_id))
        except Exception as exc:
            self._log.warning("sec: team map refresh failed, keeping the old one: %s", exc)
        return self._teams_by_user, self._teams_by_id

    # ------------------------------------------------- concurrent-session check
    def open_sessions_for(self, username: str, since_minutes: int = 720) -> list[tuple]:
        """Distinct hostnames with an ON_SHIFT today and no closing event after it.

        Uses idx_username on status_log (confirmed present in ShiftKioskTest), so
        this is an index seek. Called only on ON_SHIFT, never on every request.
        """
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                f"""SELECT DISTINCT agent_hostname
                     FROM status_log
                    WHERE agent_username = ?
                      AND status = 'ON_SHIFT'
                      AND agent_timestamp >= DATEADD(MINUTE, -?, {BERLIN_NOW_SQL})
                      AND NOT EXISTS (
                            SELECT 1 FROM status_log c
                             WHERE c.agent_username = status_log.agent_username
                               AND c.status IN ('OFF','AUTO_LOGOUT')
                               AND c.agent_timestamp > status_log.agent_timestamp
                               -- Finding 8: without this bound the correlated
                               -- subquery scanned the agent's ENTIRE history on
                               -- every ON_SHIFT. 60 kiosks do that at once at
                               -- shift start.
                               AND c.agent_timestamp >= DATEADD(MINUTE, -?, {BERLIN_NOW_SQL}))""",
                username, since_minutes, since_minutes)
            rows = cur.fetchall()
            conn.close()
            return [r[0] for r in rows]
        except Exception as exc:
            self._log.warning("sec: open_sessions_for failed: %s", exc)
            return []
