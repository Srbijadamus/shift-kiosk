# server.py — Shift Kiosk FastAPI Server
# Language: English / German | Version: 2.0.0

import asyncio, configparser, csv, hashlib, hmac, io, logging, openpyxl, re, time
from datetime import datetime, date as _date, timedelta
from typing import Optional, List
import pyodbc, uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Depends, Query, Header, UploadFile, File, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, field_validator

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
# SECURITY/TEST: both paths are overridable so a TEST INSTANCE can never read the
# live configuration or write the live log. Defaults are unchanged, so production
# behaviour is identical when the variables are unset.
import os as _os
_CONFIG_PATH = _os.environ.get("SHIFTKIOSK_CONFIG", "C:/ShiftKiosk/server/server_config.ini")
_LOG_PATH    = _os.environ.get("SHIFTKIOSK_LOG",    "C:/ShiftKiosk/server/server.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(_LOG_PATH, encoding="utf-8"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
cfg = configparser.ConfigParser()
if not cfg.read(_CONFIG_PATH, encoding="utf-8"):
    raise SystemExit(f"config not found: {_CONFIG_PATH}")
log.info("config: %s", _CONFIG_PATH)
API_KEY       = cfg["Server"]["api_key"]
DB_SERVER     = cfg["Database"]["server"]
DB_NAME       = cfg["Database"]["database"]
DB_DRIVER     = cfg["Database"]["driver"]
TEAMS_ENABLED = cfg["Notifications"].getboolean("teams_enabled", False)
TEAMS_WEBHOOK = cfg["Notifications"].get("teams_webhook_url", "")
EMAIL_ENABLED = cfg["Notifications"].getboolean("email_enabled", False)
NOTIFY_SICK   = cfg["Notifications"].getboolean("notify_sick_leave", True)
NOTIFY_ON     = cfg["Notifications"].getboolean("notify_on_shift", False)
NOTIFY_OFF    = cfg["Notifications"].getboolean("notify_off", False)
SMTP_SERVER   = cfg["Email"].get("smtp_server", "smtp.office365.com")
SMTP_PORT     = cfg["Email"].getint("smtp_port", 587)
SENDER_EMAIL  = cfg["Email"].get("sender_email", "")
SENDER_PASS   = cfg["Email"].get("sender_password", "")
RECIP_EMAIL   = cfg["Email"].get("recipient_email", "")

# ---------------------------------------------------------------------------
# Time zone — agent_timestamp is Europe/Berlin, the SQL clock is UTC (fix 2026-10-12)
# ---------------------------------------------------------------------------
# The kiosk writes status_log.agent_timestamp as the agent PC's LOCAL wall clock
# (Europe/Berlin). This SQL Server instance runs on a UTC clock, so GETDATE(),
# SYSDATETIME() and status_log.server_received (DEFAULT GETDATE()) are plain UTC
# values with no offset attached. Comparing the two clocks directly shifted every
# duration and every "today" test by the Berlin UTC offset (+2 h in CEST, +1 h in
# CET): a running shift showed "-2h 11m" instead of "0h 49m", and between 00:00
# and 02:00 Berlin the "today" queries still looked at the previous UTC day.
#
# BERLIN_NOW_SQL is the current instant as Europe/Berlin wall clock, so it is
# directly comparable with agent_timestamp. It goes through
# 'W. Europe Standard Time' (the Windows id for Europe/Berlin), which carries the
# CET/CEST rule, so summer time is applied by SQL Server and never by hand.
# SYSUTCDATETIME() is used as the source on purpose: the instance's own time zone
# then does not matter and this stays correct if that clock is ever changed.
# The OS time zone, the SQL Server time zone and every existing row stay as they
# are — only the comparison in the queries changes.
BERLIN_TZ_SQL       = "'W. Europe Standard Time'"
BERLIN_NOW_SQL      = ("CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC' "
                       "AT TIME ZONE 'W. Europe Standard Time' AS datetime2)")
BERLIN_NOW_DATE_SQL = "CAST(" + BERLIN_NOW_SQL + " AS DATE)"


def berlin_from_utc_sql(col: str) -> str:
    """SQL fragment: a UTC datetime2 column shown as Europe/Berlin wall clock.

    server_received, manual_actions.performed_at, emergency_acked_at and the
    agents timestamps are server instants and stay UTC in the database; only what
    the user sees is converted on the way out.
    """
    return ("CAST(CAST({c} AS datetime2) AT TIME ZONE 'UTC' "
            "AT TIME ZONE 'W. Europe Standard Time' AS datetime2)").format(c=col)


def _berlin_display(rows: list, *fields: str) -> list:
    """Swap each UTC field for the Europe/Berlin twin the same query computed.

    The SQL that produced `rows` selects
    ``berlin_from_utc_sql(f) AS <f>__berlin`` next to the untouched ``<f>``, so
    the column set the API exposes is unchanged and no SQL column name is
    duplicated (which would make ORDER BY ambiguous). A field that is NULL or was
    not selected keeps its original value.
    """
    for r in rows:
        for f in fields:
            v = r.pop(f + "__berlin", None)
            if v is not None:
                r[f] = v
    return rows


def berlin_today() -> _date:
    """Today's date in Europe/Berlin, taken from SQL Server.

    The database clock is UTC, so the report days the user picks must be
    Berlin days. Reading the date from the database also keeps the default
    filters correct if the server process ever runs outside Europe/Berlin,
    and it cannot drift from the Berlin clock the queries themselves use.
    """
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT " + BERLIN_NOW_DATE_SQL)
    d = cur.fetchone()[0]; conn.close()
    return _date(d.year, d.month, d.day)


# ---------------------------------------------------------------------------
# Session Tokens (HMAC-signed, 8h TTL — dashboard uses these, kiosk uses master key)
# ---------------------------------------------------------------------------
SESSION_TTL = 28800  # 8 hours

def _issue_session_token() -> str:
    ts = str(int(time.time()))
    sig = hmac.new(API_KEY.encode(), ts.encode(), hashlib.sha256).hexdigest()
    return f"{ts}.{sig}"

def _verify_session_token(token: str) -> bool:
    try:
        ts_str, sig = token.split(".", 1)
        if time.time() - int(ts_str) > SESSION_TTL:
            return False
        expected = hmac.new(API_KEY.encode(), ts_str.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig)
    except Exception:
        return False

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def get_conn():
    for drv in ["ODBC Driver 18 for SQL Server","ODBC Driver 17 for SQL Server", DB_DRIVER]:
        try:
            return pyodbc.connect(
                f"DRIVER={{{drv}}};SERVER={DB_SERVER};DATABASE={DB_NAME};"
                f"Trusted_Connection=yes;TrustServerCertificate=yes;", timeout=5)
        except Exception as e:
            last = e
    raise RuntimeError(f"DB connection failed: {last}")

def _rows(cur) -> list:
    cols = [c[0] for c in cur.description]
    rows = []
    for row in cur.fetchall():
        d = dict(zip(cols, row))
        for k, v in d.items():
            if isinstance(v, (datetime, __import__('datetime').date, __import__('datetime').time)): d[k] = str(v)
        rows.append(d)
    return rows

def db_insert_status(payload: dict, ip: str, client_version: str = None,
                     device_id: str = None) -> int:
    conn = get_conn(); cur = conn.cursor()
    # resolve agent_id by windows_username
    agent_id = None
    if payload.get("agent_username"):
        cur.execute("SELECT id FROM agents WHERE windows_username=? AND active=1", payload["agent_username"])
        row = cur.fetchone()
        if row: agent_id = row[0]
    # SECURITY (additive): client_version and device_id are persisted so a legacy
    # kiosk can be told apart from a new one -- the retirement criterion for the
    # legacy credential. ip_address now carries the SERVER-OBSERVED source address
    # instead of the empty string the caller used to pass.
    if HAS_STATUS_EXTRA_COLS:
        cur.execute(
            """INSERT INTO status_log
               (agent_username,agent_hostname,status,note,agent_timestamp,ip_address,agent_id,work_location,wic_center_id,client_version,device_id)
               OUTPUT INSERTED.id VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            payload["agent_username"], payload["agent_hostname"],
            payload["status"], payload.get("note",""), payload["timestamp"], ip, agent_id,
            payload.get("work_location", ""),
            payload.get("wic_center_id", None),
            client_version, device_id)
    else:
        # Pre-migration (or post-rollback) schema: exactly the original statement.
        cur.execute(
            """INSERT INTO status_log
               (agent_username,agent_hostname,status,note,agent_timestamp,ip_address,agent_id,work_location,wic_center_id)
               OUTPUT INSERTED.id VALUES (?,?,?,?,?,?,?,?,?)""",
            payload["agent_username"], payload["agent_hostname"],
            payload["status"], payload.get("note",""), payload["timestamp"], ip, agent_id,
            payload.get("work_location", ""),
            payload.get("wic_center_id", None))
    row = cur.fetchone(); conn.commit(); conn.close()
    return row[0] if row else -1

def db_update_notification(row_id, teams_sent, email_sent):
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("UPDATE status_log SET teams_sent=?,email_sent=? WHERE id=?",
                    1 if teams_sent else 0, 1 if email_sent else 0, row_id)
        conn.commit(); conn.close()
    except Exception as e: log.error(f"DB update notif: {e}")

def db_get_current_status() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT * FROM vw_current_status ORDER BY agent_username")
    rows = _rows(cur); conn.close(); return rows

def db_get_history(filter_date, filter_status) -> list:
    conn = get_conn(); cur = conn.cursor()
    # server_received and emergency_acked_at are server instants and stay UTC
    # in the database; the history view and its CSV export show them as
    # Europe/Berlin wall clock. The __berlin twins sit next to the untouched
    # columns, so the column set is unchanged and ORDER BY stays unambiguous.
    q = ("SELECT *, "
         + berlin_from_utc_sql("server_received") + " AS server_received__berlin, "
         + berlin_from_utc_sql("emergency_acked_at") + " AS emergency_acked_at__berlin "
         "FROM status_log WHERE 1=1")
    p = []
    if filter_date:
        # the filter the user picks is a Europe/Berlin calendar day
        q += " AND CAST(" + berlin_from_utc_sql("server_received") + " AS DATE)=?"
        p.append(filter_date)
    if filter_status: q += " AND status=?"; p.append(filter_status)
    q += " ORDER BY server_received DESC"
    cur.execute(q, *p)
    rows = _berlin_display(_rows(cur), "server_received", "emergency_acked_at")
    conn.close(); return rows

def db_get_stats() -> dict:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT status,COUNT(*) FROM vw_current_status GROUP BY status")
    stats = {r[0]:r[1] for r in cur.fetchall()}; conn.close(); return stats

def _iso_week_bounds() -> tuple:
    """Return (monday_iso, today_iso) using ISO week convention (Monday=0).

    "Today" is the Europe/Berlin day (berlin_today()), so the default range
    matches the Berlin days the reports are grouped by.
    """
    today = berlin_today()
    monday = today - timedelta(days=today.weekday())
    return monday.isoformat(), today.isoformat()

def db_get_shift_summary(date_from: str, date_to: str, filter_tl: str = None, filter_group: str = None) -> list:
    conn = get_conn(); cur = conn.cursor()
    q = """
        SELECT s.agent_username,
               COALESCE(ar.full_name, s.agent_username) AS full_name,
               COALESCE(ar.team_leader, '') AS team_leader,
               ar.agent_group AS agent_group,
               s.work_date, s.shift_start, s.shift_end,
               -- GRC fix (2026-09-15): vw_shift_summary.duration_minutes already correctly
               -- extends an ongoing (not-yet-closed) shift to the current Europe/Berlin
               -- wall clock (BERLIN_NOW_SQL) for its last
               -- segment only. The previous override below recomputed
               -- DATEDIFF(shift_start, <now>) from the day's FIRST ON_SHIFT, which
               -- reintroduced the same duplicate-ON_SHIFT merge bug for open shifts.
               s.duration_minutes AS duration_minutes,
               s.was_auto_logout,
               CASE WHEN s.shift_end IS NULL AND s.shift_start IS NOT NULL
                    THEN 1 ELSE 0 END AS is_ongoing
        FROM vw_shift_summary s
        OUTER APPLY (
            SELECT TOP 1 a.full_name, a.team_leader, a.agent_group
            FROM agents a
            -- GRC fix (2026-10-07): a blank agent_username must never resolve to
            -- an agent (12 active agents have windows_username = '').
            WHERE LTRIM(RTRIM(ISNULL(s.agent_username,''))) <> ''
              AND (a.windows_username = s.agent_username
                   OR a.full_name = s.agent_username)
            ORDER BY CASE WHEN a.windows_username = s.agent_username THEN 0 ELSE 1 END
        ) ar
        WHERE s.work_date BETWEEN ? AND ?"""
    p = [date_from, date_to]
    if filter_tl:
        q += " AND COALESCE(ar.team_leader, '') = ?"
        p.append(filter_tl)
    if filter_group:
        if filter_group == 'UNASSIGNED':
            q += " AND ar.agent_group IS NULL"
        else:
            q += " AND ar.agent_group = ?"
            p.append(filter_group)
    q += " ORDER BY s.work_date DESC, s.shift_start DESC"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_worked_report(date_from: str, date_to: str, filter_tl: str = None, filter_group: str = None) -> list:
    rows = db_get_shift_summary(date_from, date_to, filter_tl, filter_group)
    agents: dict = {}
    for r in rows:
        key = r['agent_username']
        if key not in agents:
            agents[key] = {
                'agent_username': key,
                'full_name': r['full_name'],
                'team_leader': r['team_leader'],
                'agent_group': r.get('agent_group'),
                '_days': set(),
                '_total_min': 0,
                'auto_logouts': 0,
            }
        agents[key]['_days'].add(r['work_date'])
        if r['duration_minutes'] is not None:
            agents[key]['_total_min'] += int(r['duration_minutes'])
        if r['was_auto_logout']:
            agents[key]['auto_logouts'] += 1
    result = []
    for a in agents.values():
        days = len(a['_days'])
        total_min = a['_total_min']
        avg_min = total_min / days if days > 0 else 0
        result.append({
            'full_name': a['full_name'],
            'agent_username': a['agent_username'],
            'team_leader': a['team_leader'],
            'agent_group': a['agent_group'],
            'days_worked': days,
            'total_hours': round(total_min / 60, 2),
            'avg_hours_day': round(avg_min / 60, 2),
            'auto_logouts': a['auto_logouts'],
        })
    result.sort(key=lambda x: (x['full_name'] or x['agent_username']).lower())
    return result

def db_get_logout_audit(date_from: str, date_to: str, type_filter: str = 'all') -> list:
    conn = get_conn(); cur = conn.cursor()
    q = f"""
        WITH arrivals AS (
            SELECT
                sl.agent_id,
                COALESCE(a.full_name, sl.agent_username) AS full_name,
                COALESCE(a.team_leader, '') AS team_leader,
                COALESCE(wc.city, '') AS wic_center,
                CAST(sl.agent_timestamp AS DATE) AS shift_date,
                MIN(sl.agent_timestamp) AS check_in
            FROM status_log sl
            LEFT JOIN agents a ON a.id = sl.agent_id
            LEFT JOIN wic_centers wc ON wc.id = sl.wic_center_id
            WHERE sl.status = 'ON_SHIFT'
              AND sl.agent_id IS NOT NULL
              AND CAST(sl.agent_timestamp AS DATE) BETWEEN ? AND ?
            GROUP BY
                sl.agent_id, sl.agent_username,
                COALESCE(a.full_name, sl.agent_username),
                COALESCE(a.team_leader, ''),
                COALESCE(wc.city, ''),
                CAST(sl.agent_timestamp AS DATE)
        )
        SELECT
            CONVERT(NVARCHAR(10), ar.shift_date, 120) AS date,
            ar.full_name,
            ar.team_leader,
            ar.wic_center,
            ar.check_in,
            dep.departure_ts AS check_out,
            CASE
                WHEN dep.departure_ts IS NOT NULL
                THEN DATEDIFF(MINUTE, ar.check_in, dep.departure_ts)
                ELSE NULL
            END AS minutes_worked,
            CASE
                WHEN dep.dep_status = 'AUTO_LOGOUT' THEN 'AUTO'
                WHEN dep.dep_status = 'OFF' AND dep.dep_hostname = 'MANUAL' THEN 'MANUAL'
                WHEN dep.dep_status = 'OFF' THEN 'SELF'
                WHEN dep.departure_ts IS NULL THEN 'OPEN'
                ELSE 'SELF'
            END AS logout_type,
            CASE
                WHEN dep.dep_status = 'OFF' AND dep.dep_hostname = 'MANUAL'
                THEN CASE
                    WHEN dep.dep_note LIKE 'Manual logout by % /%'
                         AND CHARINDEX(' / ', dep.dep_note) > 18
                    THEN LTRIM(RTRIM(SUBSTRING(dep.dep_note, 18, CHARINDEX(' / ', dep.dep_note) - 18)))
                    ELSE dep.dep_hostname
                END
                WHEN dep.dep_status = 'AUTO_LOGOUT' THEN 'System'
                ELSE NULL
            END AS closed_by,
            CASE
                WHEN dep.departure_ts IS NOT NULL
                     AND DATEDIFF(MINUTE, ar.check_in, dep.departure_ts) >= 540 THEN 1
                ELSE 0
            END AS over_threshold,
            CASE
                WHEN dep.departure_ts IS NOT NULL
                     AND DATEDIFF(MINUTE, ar.check_in, dep.departure_ts) < 0 THEN 1
                ELSE 0
            END AS is_invalid
        FROM arrivals ar
        OUTER APPLY (
            SELECT TOP 1
                d.status AS dep_status,
                d.agent_hostname AS dep_hostname,
                d.note AS dep_note,
                d.agent_timestamp AS departure_ts
            FROM status_log d
            WHERE d.agent_id = ar.agent_id
              AND CAST(d.agent_timestamp AS DATE) = ar.shift_date
              AND d.status IN ('OFF', 'AUTO_LOGOUT')
              AND d.agent_timestamp > ar.check_in
            ORDER BY d.agent_timestamp ASC, d.id ASC
        ) dep
        WHERE dep.departure_ts IS NOT NULL
           OR ar.shift_date < {BERLIN_NOW_DATE_SQL}
        ORDER BY ar.shift_date DESC, ar.full_name
    """
    cur.execute(q, date_from, date_to)
    rows = _rows(cur); conn.close()
    if type_filter and type_filter.upper() != 'ALL':
        tf = type_filter.upper()
        rows = [r for r in rows if (r.get('logout_type') or '') == tf]
    return rows

def db_get_wic_attendance(date_from: str, date_to: str, filter_center_id=None) -> list:
    conn = get_conn(); cur = conn.cursor()
    center_filter = "AND sl.wic_center_id = ?" if filter_center_id else ""
    q = f"""
        WITH arrivals AS (
            SELECT sl.agent_id,
                   COALESCE(a.full_name, sl.agent_username) AS full_name,
                   COALESCE(a.team_leader, '') AS team_leader,
                   sl.wic_center_id,
                   wc.city AS center_name,
                   CAST(sl.agent_timestamp AS DATE) AS event_date,
                   MIN(sl.agent_timestamp) AS arrival_ts
            FROM status_log sl
            LEFT JOIN agents a ON a.id = sl.agent_id
            LEFT JOIN wic_centers wc ON wc.id = sl.wic_center_id
            WHERE sl.status = 'ON_SHIFT'
              AND sl.wic_center_id IS NOT NULL
              AND sl.agent_id IS NOT NULL
              AND CAST(sl.agent_timestamp AS DATE) BETWEEN ? AND ?
              {center_filter}
            GROUP BY sl.agent_id,
                     COALESCE(a.full_name, sl.agent_username),
                     COALESCE(a.team_leader, ''),
                     sl.wic_center_id, wc.city,
                     CAST(sl.agent_timestamp AS DATE)
        ),
        departures AS (
            SELECT agent_id,
                   CAST(agent_timestamp AS DATE) AS event_date,
                   MAX(agent_timestamp) AS departure_ts
            FROM status_log
            WHERE status IN ('OFF', 'AUTO_LOGOUT')
              AND agent_id IS NOT NULL
              AND CAST(agent_timestamp AS DATE) BETWEEN ? AND ?
            GROUP BY agent_id, CAST(agent_timestamp AS DATE)
        ),
        pauses AS (
            SELECT agent_id,
                   CAST(agent_timestamp AS DATE) AS event_date,
                   SUM(DATEDIFF(MINUTE, agent_timestamp, next_ts)) AS pause_minutes
            FROM (
                SELECT agent_id, agent_timestamp,
                       LEAD(agent_timestamp) OVER (
                           PARTITION BY agent_id, CAST(agent_timestamp AS DATE)
                           ORDER BY agent_timestamp
                       ) AS next_ts
                FROM status_log
                WHERE status = 'PAUSE'
                  AND agent_id IS NOT NULL
                  AND CAST(agent_timestamp AS DATE) BETWEEN ? AND ?
            ) p
            WHERE next_ts IS NOT NULL
            GROUP BY agent_id, CAST(agent_timestamp AS DATE)
        )
        SELECT ar.agent_id, ar.full_name, ar.team_leader,
               ar.wic_center_id, ar.center_name,
               CONVERT(NVARCHAR(10), ar.event_date, 120) AS event_date,
               ar.arrival_ts, de.departure_ts,
               ISNULL(pa.pause_minutes, 0) AS pause_minutes,
               CASE
                   WHEN de.departure_ts IS NOT NULL THEN
                       CASE WHEN DATEDIFF(MINUTE, ar.arrival_ts, de.departure_ts)
                                 - ISNULL(pa.pause_minutes, 0) < 0 THEN 0
                            ELSE DATEDIFF(MINUTE, ar.arrival_ts, de.departure_ts)
                                 - ISNULL(pa.pause_minutes, 0) END
                   ELSE
                       CASE WHEN DATEDIFF(MINUTE, ar.arrival_ts, {BERLIN_NOW_SQL})
                                 - ISNULL(pa.pause_minutes, 0) < 0 THEN 0
                            ELSE DATEDIFF(MINUTE, ar.arrival_ts, {BERLIN_NOW_SQL})
                                 - ISNULL(pa.pause_minutes, 0) END
               END AS worked_minutes
        FROM arrivals ar
        LEFT JOIN departures de ON de.agent_id = ar.agent_id
                               AND de.event_date = ar.event_date
        LEFT JOIN pauses pa ON pa.agent_id = ar.agent_id
                           AND pa.event_date = ar.event_date
        ORDER BY ar.event_date DESC, ar.full_name, ar.center_name
    """
    params = [date_from, date_to]
    if filter_center_id:
        params.append(filter_center_id)
    params += [date_from, date_to, date_from, date_to]
    cur.execute(q, *params)
    rows = _rows(cur); conn.close()
    return rows

def db_get_attendance(filter_date=None, filter_tl=None, filter_group=None) -> list:
    conn = get_conn(); cur = conn.cursor()
    # d is the SQL date expression; when a specific date is given, use a ? parameter
    # (it appears in the daily_events CTE, in the output work_date and in the
    # vw_shift_summary join below -- hence dp carries 3 copies of filter_date).
    if filter_date:
        d = "CAST(? AS DATE)"
        dp = [filter_date] * 3
    else:
        d = BERLIN_NOW_DATE_SQL
        dp = []
    # FIX (duplicate rows, 2026-10-06): every status_log event is resolved to exactly
    # ONE agent inside daily_events (by agent_id when the client sent one, otherwise by
    # the agent that owns that windows_username) and every join below is then made on
    # a.id. The previous version joined agents to subqueries grouped by
    # (agent_username, agent_id) using a username-OR-id predicate. As soon as one
    # agent's day contained BOTH legacy rows (agent_id NULL, written by the 2.1.1
    # client) and rows written by the new 3.0.0-ng client, that agent matched two
    # different groups and the OR turned into a cross-product: agent 287 got
    # 2 first_on groups x 2 last_on groups = 4 identical-looking rows.
    q = """WITH daily_events AS (
             SELECT a.id AS resolved_agent_id, s.status, s.agent_timestamp, s.note,
                    s.emergency_acked, s.emergency_acked_by, s.id, s.work_location,
                    s.wic_center_id,
                    ROW_NUMBER() OVER (
                      PARTITION BY a.id ORDER BY s.agent_timestamp DESC, s.id DESC
                    ) AS rn
             FROM agents a
             -- GRC fix (2026-10-07): a blank agent_username must never join to an
             -- agent (12 active agents have windows_username = '').
             JOIN status_log s ON (a.id=s.agent_id
                  OR (a.windows_username=s.agent_username
                      AND LTRIM(RTRIM(ISNULL(s.agent_username,''))) <> ''))
             WHERE CAST(s.agent_timestamp AS DATE)={d}
           )
           SELECT a.id AS agent_id, a.full_name, a.team_leader, a.windows_username,
           a.employee_id, a.location, a.agent_group,
           {d} AS work_date,
           sl.status AS current_status, sl.agent_timestamp AS last_event_time,
           first_on.agent_timestamp AS checkin_time,
           last_off.agent_timestamp AS checkout_time,
           CASE
             WHEN sl.status IN ('OFF','AUTO_LOGOUT') THEN 'DONE'
             WHEN sl.status='EMERGENCY' THEN 'EMERGENCY'
             WHEN sl.status='SICK_LEAVE' THEN 'SICK'
             WHEN sl.status='PAUSE' THEN 'PAUSE'
             WHEN sl.status='ON_SHIFT' THEN 'ACTIVE'
             ELSE 'NOT_CHECKED_IN'
           END AS attendance_status,
           -- GRC fix (2026-09-15): use vw_shift_summary's duration_minutes (which excludes
           -- duplicate ON_SHIFT->ON_SHIFT gaps after e.g. a Windows Update restart) instead
           -- of DATEDIFF(first ON_SHIFT, last close), which merged the gap into the total.
           -- The view holds one row per username/hostname/day, not per agent/day, so the
           -- day's hosts are summed into the single agent/day row this endpoint returns.
           vws.duration_minutes AS minutes_on_shift,
           sl.note AS status_note,
           ISNULL(sl.emergency_acked, 0) AS emergency_acked,
           sl.emergency_acked_by, sl.id AS status_log_id,
           ISNULL(sl.work_location, '') AS work_location,
           -- FIRST ON_SHIFT of the day (the check-in), not the latest event: work_location
           -- is only written on the ON_SHIFT event, so a completed (DONE) day's latest event
           -- is OFF with a blank work_location. These day_* fields let Pulse attribute the day
           -- to the centre the agent actually checked in at (wic_center_id -> wic_centers) and
           -- exclude a HOME_OFFICE check-in reliably for past days.
           ISNULL(first_on.work_location, '') AS day_work_location,
           first_on.wic_center_id AS day_wic_center_id,
           ISNULL(wc.location, '') AS day_wic_center_location,
           ISNULL(wc.city, '') AS day_wic_center_city
           FROM agents a
           LEFT JOIN daily_events sl ON a.id=sl.resolved_agent_id AND sl.rn=1
           LEFT JOIN (
             SELECT resolved_agent_id, agent_timestamp, work_location, wic_center_id,
                    ROW_NUMBER() OVER (PARTITION BY resolved_agent_id ORDER BY agent_timestamp ASC, id ASC) AS rn
             FROM daily_events WHERE status='ON_SHIFT'
           ) first_on ON a.id=first_on.resolved_agent_id AND first_on.rn=1
           LEFT JOIN wic_centers wc ON wc.id = first_on.wic_center_id
           LEFT JOIN (
             SELECT resolved_agent_id, MAX(agent_timestamp) AS agent_timestamp
             FROM daily_events WHERE status IN ('OFF','AUTO_LOGOUT')
             GROUP BY resolved_agent_id
           ) last_off ON a.id=last_off.resolved_agent_id
           LEFT JOIN (
             SELECT agent_username, work_date, SUM(duration_minutes) AS duration_minutes
             FROM vw_shift_summary
             GROUP BY agent_username, work_date
           ) vws
             ON vws.agent_username = a.windows_username AND vws.work_date = {d}
                AND LTRIM(RTRIM(ISNULL(vws.agent_username,''))) <> ''
           WHERE a.active=1""".format(d=d)
    p = dp[:]
    if filter_tl: q += " AND a.team_leader=?"; p.append(filter_tl)
    if filter_group:
        if filter_group == 'UNASSIGNED':
            q += " AND a.agent_group IS NULL"
        else:
            q += " AND a.agent_group=?"; p.append(filter_group)
    q += " ORDER BY CASE WHEN first_on.agent_timestamp IS NULL THEN 0 ELSE 1 END, a.full_name"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_shift_status(username: str) -> dict:
    """GRC fix (kiosk startup resume, Fix 1/5): report whether this agent already has an
    open shift today (latest status not OFF/AUTO_LOGOUT) and, if so, when it started
    (first ON_SHIFT of today), so the kiosk can resume Phase2 instead of writing a
    duplicate ON_SHIFT, and can base the 9h AUTO_LOGOUT timer on the real shift start."""
    conn = get_conn(); cur = conn.cursor()
    cur.execute(
        f"""SELECT TOP 1 status, agent_timestamp
           FROM status_log
           WHERE agent_username=? AND CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL}
           ORDER BY agent_timestamp DESC, id DESC""", username)
    last = cur.fetchone()
    is_open = bool(last) and last[0] not in ("OFF", "AUTO_LOGOUT")
    shift_start = None
    if is_open:
        cur.execute(
            f"""SELECT MIN(agent_timestamp) FROM status_log
               WHERE agent_username=? AND status='ON_SHIFT'
               AND CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL}""", username)
        row = cur.fetchone()
        shift_start = str(row[0]) if row and row[0] else None
    conn.close()
    return {"open": is_open, "status": last[0] if last else None, "shift_start": shift_start}

def db_get_teams() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT DISTINCT team_leader FROM agents WHERE active=1 AND team_leader IS NOT NULL AND team_leader != '' ORDER BY team_leader")
    teams = [r[0] for r in cur.fetchall()]; conn.close(); return teams

def db_get_agents(filter_tl=None, active_only=True) -> list:
    conn = get_conn(); cur = conn.cursor()
    # created_at / updated_at are server instants stored in UTC; they are the
    # "Created / Updated" columns of the agents CSV export -> Europe/Berlin.
    q = ("SELECT *, "
         + berlin_from_utc_sql("created_at") + " AS created_at__berlin, "
         + berlin_from_utc_sql("updated_at") + " AS updated_at__berlin "
         "FROM agents WHERE 1=1")
    p = []
    if active_only: q += " AND active=1"
    if filter_tl: q += " AND team_leader=?"; p.append(filter_tl)
    q += " ORDER BY full_name"
    cur.execute(q, *p)
    rows = _berlin_display(_rows(cur), "created_at", "updated_at")
    conn.close(); return rows

def db_get_audit_log() -> list:
    conn = get_conn(); cur = conn.cursor()
    # performed_at is a server instant stored in UTC and is the "who changed
    # what, and when" column the Audit Log shows -> Europe/Berlin on the way out.
    cur.execute("SELECT ma.*, a.full_name AS agent_full_name, "
                + berlin_from_utc_sql("ma.performed_at") + " AS performed_at__berlin "
                "FROM manual_actions ma JOIN agents a ON ma.agent_id=a.id "
                "ORDER BY ma.performed_at DESC")
    rows = _berlin_display(_rows(cur), "performed_at")
    conn.close(); return rows

# ---------------------------------------------------------------------------
# WIC Centers
# ---------------------------------------------------------------------------
def db_init():
    conn = get_conn(); cur = conn.cursor()
    for col, defn in [
        ("primary_kid",   "NVARCHAR(20)"),
        ("secondary_kid", "NVARCHAR(20)"),
        ("infosys_email", "NVARCHAR(200)"),
        ("eon_email",     "NVARCHAR(200)"),
        ("wic_location",  "NVARCHAR(500)"),
    ]:
        cur.execute(
            f"IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('agents') AND name='{col}') "
            f"ALTER TABLE agents ADD {col} {defn}")
    # Drop old wic_centers schema (open_time/close_time) so new schema can be created
    cur.execute(
        "IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('wic_centers') AND name='open_time') "
        "DROP TABLE wic_centers")
    conn.commit()
    cur.execute("""
        IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name='wic_centers')
        CREATE TABLE wic_centers (
            id INT IDENTITY PRIMARY KEY,
            city NVARCHAR(200) NOT NULL,
            location NVARCHAR(500),
            address NVARCHAR(500),
            monday NVARCHAR(100), tuesday NVARCHAR(100), wednesday NVARCHAR(100),
            thursday NVARCHAR(100), friday NVARCHAR(100),
            saturday NVARCHAR(100), sunday NVARCHAR(100),
            active BIT DEFAULT 1,
            created_at DATETIME DEFAULT GETDATE()
        )
    """)
    conn.commit()
    # status_log column migrations — best-effort; skipped silently if table doesn't exist yet
    for col, defn in [
        ("server_received",   "DATETIME DEFAULT GETDATE()"),
        ("emergency_acked",   "BIT DEFAULT 0"),
        ("emergency_acked_by","NVARCHAR(200)"),
        ("teams_sent",        "BIT DEFAULT 0"),
        ("email_sent",        "BIT DEFAULT 0"),
        ("work_location",     "NVARCHAR(50) DEFAULT ''"),
        ("wic_center_id",    "INT NULL"),
    ]:
        try:
            cur.execute(
                f"IF OBJECT_ID('status_log', 'U') IS NOT NULL AND "
                f"NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id=OBJECT_ID('status_log') AND name='{col}') "
                f"ALTER TABLE status_log ADD {col} {defn}")
            conn.commit()
        except Exception:
            try: conn.rollback()
            except: pass
    # Add FK from status_log.wic_center_id → wic_centers.id (best-effort, skipped if already exists)
    try:
        cur.execute(
            "IF OBJECT_ID('status_log','U') IS NOT NULL AND "
            "NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name='FK_status_log_wic_center_id') "
            "ALTER TABLE status_log ADD CONSTRAINT FK_status_log_wic_center_id "
            "FOREIGN KEY (wic_center_id) REFERENCES wic_centers(id)")
        conn.commit()
    except Exception:
        try: conn.rollback()
        except: pass
    conn.close()

def db_get_wic_centers() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT * FROM wic_centers WHERE active=1 ORDER BY city, location")
    rows = _rows(cur); conn.close(); return rows

def db_get_wic_agents() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM sys.columns WHERE object_id=OBJECT_ID('wic_centers') AND name='opening_day'")
    has_od = cur.fetchone()[0] > 0
    od_col = "ISNULL(wc.opening_day,'')" if has_od else "''"
    cur.execute("SELECT COUNT(*) FROM sys.columns WHERE object_id=OBJECT_ID('status_log') AND name='wic_center_id'")
    has_wic_col = cur.fetchone()[0] > 0
    if has_wic_col:
        actual_sel = "last_on.wic_center_id AS actual_wic_center_id, ISNULL(last_on.work_location,'') AS actual_work_location"
        actual_join = f"""
        LEFT JOIN (
            SELECT agent_id, wic_center_id, work_location,
                   ROW_NUMBER() OVER (PARTITION BY agent_id ORDER BY agent_timestamp DESC, id DESC) AS rn
            FROM status_log
            WHERE status='ON_SHIFT' AND CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL}
        ) last_on ON a.id=last_on.agent_id AND last_on.rn=1"""
    else:
        actual_sel = "NULL AS actual_wic_center_id, '' AS actual_work_location"
        actual_join = ""
    cur.execute(f"""
        SELECT wc.id, wc.city, wc.location,
               {od_col} AS opening_day,
               wc.monday, wc.tuesday, wc.wednesday, wc.thursday, wc.friday,
               war.role,
               a.full_name, a.team_leader,
               first_on.agent_timestamp AS checkin_time,
               last_off.agent_timestamp AS checkout_time,
               last_ev.status AS current_status,
               {actual_sel},
               ISNULL(pause_calc.pause_minutes, 0) AS pause_minutes
        FROM wic_centers wc
        LEFT JOIN wic_agent_roles war ON war.wic_center_id = wc.id AND war.active = 1
        LEFT JOIN agents a ON a.id = war.agent_id AND a.active = 1
        LEFT JOIN (
            SELECT agent_id, MIN(agent_timestamp) AS agent_timestamp
            FROM status_log WHERE status='ON_SHIFT'
            AND CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL}
            GROUP BY agent_id
        ) first_on ON a.id=first_on.agent_id
        LEFT JOIN (
            SELECT agent_id, MAX(agent_timestamp) AS agent_timestamp
            FROM status_log WHERE status IN ('OFF','AUTO_LOGOUT')
            AND CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL}
            GROUP BY agent_id
        ) last_off ON a.id=last_off.agent_id
        LEFT JOIN (
            SELECT agent_id, status,
                   ROW_NUMBER() OVER (PARTITION BY agent_id ORDER BY agent_timestamp DESC, id DESC) AS rn
            FROM status_log
            WHERE CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL}
        ) last_ev ON a.id=last_ev.agent_id AND last_ev.rn=1
        {actual_join}
        LEFT JOIN (
            SELECT agent_id,
                   SUM(DATEDIFF(MINUTE, agent_timestamp, next_ts)) AS pause_minutes
            FROM (
                SELECT agent_id, agent_timestamp,
                       LEAD(agent_timestamp) OVER (PARTITION BY agent_id ORDER BY agent_timestamp) AS next_ts
                FROM status_log
                WHERE CAST(agent_timestamp AS DATE)={BERLIN_NOW_DATE_SQL} AND status='PAUSE'
            ) p WHERE next_ts IS NOT NULL
            GROUP BY agent_id
        ) pause_calc ON a.id=pause_calc.agent_id
        WHERE wc.active=1
        ORDER BY wc.city, wc.location, war.role, a.full_name
    """)
    rows = cur.fetchall(); conn.close()
    day_labels = [('Mo', 0), ('Di', 1), ('Mi', 2), ('Do', 3), ('Fr', 4)]
    centers = {}
    for row in rows:
        cid, city, location, opening_day, mon, tue, wed, thu, fri, role, full_name, \
            team_leader, cin, cout, cstatus, actual_wic_id, actual_work_loc, pause_min = row
        if cid not in centers:
            day_hours = [mon, tue, wed, thu, fri]
            lines = []
            for label, idx in day_labels:
                h = (day_hours[idx] or '').strip()
                if h and h.lower() != 'closed':
                    lines.append(f"{label}. {h}")
            centers[cid] = {'id': cid, 'city': city, 'location': location or '',
                            'opening_day': opening_day or '',
                            'hours': lines,
                            'main': [], 'backup': [], 'regional': []}
        if full_name:
            agent = {'name': full_name, 'team_leader': team_leader or '',
                     'checkin': str(cin) if cin else '', 'checkout': str(cout) if cout else '',
                     'status': cstatus or '',
                     'actual_wic_center_id': actual_wic_id,
                     'actual_work_location': actual_work_loc or '',
                     'pause_minutes': int(pause_min) if pause_min else 0}
            rk = (role or '').upper()
            if rk == 'MAIN': centers[cid]['main'].append(agent)
            elif rk == 'BACKUP': centers[cid]['backup'].append(agent)
            elif rk == 'REGIONAL': centers[cid]['regional'].append(agent)
    return list(centers.values())

def db_get_wic_coverage(filter_date: str, wic_id: int):
    conn = get_conn(); cur = conn.cursor()
    cur.execute(
        "SELECT id, city, location, address, monday, tuesday, wednesday, thursday, friday, saturday, sunday "
        "FROM wic_centers WHERE id=? AND active=1", wic_id)
    wic_row = cur.fetchone()
    if not wic_row:
        conn.close(); return None
    wic_city   = wic_row[1] or ""
    wic_addr   = wic_row[3] or ""
    day_cols   = ("monday","tuesday","wednesday","thursday","friday","saturday","sunday")
    hours_map  = {day_cols[i]: (wic_row[4 + i] or "") for i in range(7)}
    try:
        d_obj    = datetime.strptime(filter_date, "%Y-%m-%d")
        day_name = day_cols[d_obj.weekday()]
    except Exception:
        day_name = "monday"
    hours_str     = hours_map.get(day_name, "")
    times         = re.findall(r"\d{1,2}:\d{2}", hours_str)
    wic_open_str  = times[0]  if len(times) >= 2 else ""
    wic_close_str = times[-1] if len(times) >= 2 else ""
    def _mins(s):
        if not s: return None
        h, m = map(int, s.split(":")); return h * 60 + m
    wic_open_min  = _mins(wic_open_str)
    wic_close_min = _mins(wic_close_str)
    # wic_first: first ON_SHIFT at THIS center today (Einchecken display)
    # last_wic:  most-recent ON_SHIFT at ANY WIC center today (stored value HOME_OFFICE excluded)
    # covered = last_wic is THIS center AND no global OFF came after it
    cur.execute("""
        SELECT a.full_name, a.team_leader,
               wic_first.agent_timestamp AS checkin_time,
               last_off.agent_timestamp  AS checkout_time,
               last_wic.wic_center_id    AS current_wic_id,
               last_wic.agent_timestamp  AS last_wic_ts
        FROM agents a
        LEFT JOIN (
          SELECT agent_username, agent_id, MIN(agent_timestamp) AS agent_timestamp
          FROM status_log WHERE status='ON_SHIFT'
          AND wic_center_id = ?
          AND CAST(agent_timestamp AS DATE) = CAST(? AS DATE)
          GROUP BY agent_username, agent_id
        ) wic_first ON (a.windows_username=wic_first.agent_username OR a.id=wic_first.agent_id)
        LEFT JOIN (
          SELECT agent_username, agent_id, MAX(agent_timestamp) AS agent_timestamp
          FROM status_log WHERE status IN ('OFF','AUTO_LOGOUT')
          AND CAST(agent_timestamp AS DATE) = CAST(? AS DATE)
          GROUP BY agent_username, agent_id
        ) last_off ON (a.windows_username=last_off.agent_username OR a.id=last_off.agent_id)
        LEFT JOIN (
          SELECT agent_username, agent_id, wic_center_id, agent_timestamp
          FROM (
            SELECT agent_username, agent_id, wic_center_id, agent_timestamp,
                   ROW_NUMBER() OVER (PARTITION BY agent_id ORDER BY agent_timestamp DESC, id DESC) AS rn
            FROM status_log
            WHERE status='ON_SHIFT' AND wic_center_id IS NOT NULL
            AND CAST(agent_timestamp AS DATE) = CAST(? AS DATE)
          ) x WHERE rn=1
        ) last_wic ON (a.windows_username=last_wic.agent_username OR a.id=last_wic.agent_id)
        WHERE a.active=1
        ORDER BY a.full_name
    """, wic_id, filter_date, filter_date, filter_date)
    agents = []
    for row in cur.fetchall():
        full_name, team_leader, checkin_dt, checkout_dt, current_wic_id, last_wic_ts = row
        covered = (
            current_wic_id is not None and
            current_wic_id == wic_id and
            last_wic_ts is not None and
            (checkout_dt is None or checkout_dt < last_wic_ts)
        )
        agents.append({
            "full_name":    full_name    or "",
            "team_leader":  team_leader  or "",
            "checkin_time": str(checkin_dt)  if checkin_dt  else None,
            "checkout_time":str(checkout_dt) if checkout_dt else None,
            "wic_open":     wic_open_str,
            "wic_close":    wic_close_str,
            "covered":      covered,
        })
    conn.close()
    return {"date": filter_date,
            "wic": {"id": wic_id, "name": wic_city, "address": wic_addr},
            "agents": agents,
            "hours_str": hours_str}

# ---------------------------------------------------------------------------
# Excel Import
# ---------------------------------------------------------------------------
def import_agents_from_excel(file_bytes: bytes) -> dict:
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    inserted = updated = skipped = 0
    errors = []

    conn = get_conn(); cur = conn.cursor()

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        if sheet_name.lower() in ('resigned', 'resigned agents'): continue

        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2: continue

        # Detect header row - look for row with 'name' or 'employee name'
        header_idx = None
        headers = []
        for i, row in enumerate(rows[:10]):
            row_lower = [str(c).lower().strip() if c else '' for c in row]
            if any(h in row_lower for h in ['employee name', 'name', 'emp id', 'id']):
                header_idx = i
                headers = row_lower
                break

        if header_idx is None: continue

        # Map column indices
        def col(names):
            for n in names:
                for i, h in enumerate(headers):
                    if n in h: return i
            return None

        idx_emp   = col(['emp id', 'id'])
        idx_name  = col(['employee name', 'name'])
        idx_tl    = col(['team leader', 'team lead'])
        idx_loc   = col(['wic location', 'location'])
        idx_eng   = col(['engagement'])
        idx_win   = col(['windows_username', 'windows username', 'username'])
        idx_grp   = col(['agent_group', 'agent group', 'group', 'grupa'])

        if idx_name is None or idx_tl is None:
            errors.append(f"Sheet '{sheet_name}': Missing required columns (name/team leader)")
            continue

        _VALID_GROUPS = {'WIC', 'VOICE', 'VWIC', 'BO'}
        for row_num, row in enumerate(rows[header_idx+1:], start=header_idx+2):
            try:
                name = str(row[idx_name]).strip() if row[idx_name] else ''
                tl   = str(row[idx_tl]).strip()   if row[idx_tl]   else ''
                if not name or name in ('None','') or not tl or tl in ('None',''): continue

                # Split name into first/last
                parts = name.strip().split()
                if len(parts) == 0: continue
                elif len(parts) == 1:
                    first, last = parts[0], ''
                else:
                    first = parts[0]
                    last  = ' '.join(parts[1:])

                emp_id  = str(row[idx_emp]).strip()  if idx_emp  is not None and row[idx_emp]  else ''
                loc     = str(row[idx_loc]).strip()  if idx_loc  is not None and row[idx_loc]  else ''
                eng     = str(row[idx_eng]).strip()  if idx_eng  is not None and row[idx_eng]  else ''
                win_usr = str(row[idx_win]).strip()  if idx_win  is not None and row[idx_win]  else ''
                grp     = str(row[idx_grp]).strip().upper() if idx_grp is not None and row[idx_grp] else ''

                # Clean up N/A values
                _na = ('#N/A', 'N/A', 'None', 'nan', '')
                if emp_id  in _na: emp_id  = ''
                if loc     in _na: loc     = ''
                if eng     in _na: eng     = ''
                if win_usr in _na: win_usr = ''
                if grp not in _VALID_GROUPS: grp = ''

                # Check if agent exists
                existing = None
                if emp_id:
                    cur.execute("SELECT id FROM agents WHERE employee_id=?", emp_id)
                    existing = cur.fetchone()
                if not existing:
                    cur.execute("SELECT id FROM agents WHERE first_name=? AND last_name=?", first, last)
                    existing = cur.fetchone()

                if existing:
                    # agent_group is only overwritten when the sheet provides a recognized
                    # value (grp<>''), so existing classifications are never wiped out by
                    # a re-import that lacks the optional column.
                    cur.execute("""UPDATE agents SET team_leader=?,location=?,engagement=?,
                                   windows_username=CASE WHEN ?<>'' THEN ? ELSE windows_username END,
                                   agent_group=CASE WHEN ?<>'' THEN ? ELSE agent_group END,
                                   updated_at=GETDATE() WHERE id=?""",
                                tl, loc, eng, win_usr, win_usr, grp, grp, existing[0])
                    updated += 1
                else:
                    cur.execute("""INSERT INTO agents
                                   (first_name,last_name,team_leader,employee_id,
                                    windows_username,location,engagement,agent_group,active)
                                   VALUES (?,?,?,?,?,?,?,?,1)""",
                                first, last, tl, emp_id, win_usr, loc, eng, grp or None)
                    inserted += 1

            except Exception as e:
                errors.append(f"Sheet '{sheet_name}' row {row_num}: {e}")
                skipped += 1

    conn.commit(); conn.close()
    return {"inserted": inserted, "updated": updated, "skipped": skipped, "errors": errors}

# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------
async def send_teams(payload: dict, subject_override=None):
    if not TEAMS_ENABLED or not TEAMS_WEBHOOK: return False
    import httpx
    title = subject_override or f"Shift Status Update -- {payload['status']}"
    card = {"type":"message","attachments":[{"contentType":"application/vnd.microsoft.card.adaptive","content":{
        "$schema":"http://adaptivecards.io/schemas/adaptive-card.json",
        "type":"AdaptiveCard","version":"1.4","body":[
            {"type":"TextBlock","size":"Large","weight":"Bolder","text":title},
            {"type":"FactSet","facts":[
                {"title":"Agent:","value":payload.get("agent_username","")},
                {"title":"Full Name:","value":payload.get("full_name","")},
                {"title":"Team Leader:","value":payload.get("team_leader","")},
                {"title":"Status:","value":payload["status"]},
                {"title":"Time:","value":payload["timestamp"]},
                {"title":"Note:","value":payload.get("note","--")},
            ]}
        ]
    }}]}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(TEAMS_WEBHOOK, json=card)
            return r.status_code < 300
    except Exception as e:
        log.error(f"Teams failed: {e}"); return False

async def send_email(payload: dict, subject_override=None):
    if not EMAIL_ENABLED or not SENDER_EMAIL: return False
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    subject = subject_override or f"[ShiftKiosk] {payload['status']} -- {payload.get('agent_username','')}"
    html = f"""<html><body><h2>Shift Status Update</h2>
    <table border='1' cellpadding='6'>
      <tr><td><b>Agent</b></td><td>{payload.get('agent_username','')}</td></tr>
      <tr><td><b>Full Name</b></td><td>{payload.get('full_name','')}</td></tr>
      <tr><td><b>Team Leader</b></td><td>{payload.get('team_leader','')}</td></tr>
      <tr><td><b>Status</b></td><td>{payload['status']}</td></tr>
      <tr><td><b>Time / Zeit</b></td><td>{payload['timestamp']}</td></tr>
      <tr><td><b>Note / Notiz</b></td><td>{payload.get('note','--')}</td></tr>
    </table></body></html>"""
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"]=subject; msg["From"]=SENDER_EMAIL; msg["To"]=RECIP_EMAIL
        msg.attach(MIMEText(html,"html"))
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=10) as smtp:
            smtp.starttls(); smtp.login(SENDER_EMAIL, SENDER_PASS)
            smtp.sendmail(SENDER_EMAIL, RECIP_EMAIL, msg.as_string())
        return True
    except Exception as e:
        log.error(f"Email failed: {e}"); return False

def should_notify(status: str) -> bool:
    return {"ON_SHIFT":NOTIFY_ON,"SICK_LEAVE":NOTIFY_SICK,"OFF":True,
            "EMERGENCY":True,"AUTO_LOGOUT":True}.get(status, False)

def get_agent_info(agent_username: str) -> dict:
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("SELECT full_name, team_leader FROM agents WHERE windows_username=? AND active=1", agent_username)
        row = cur.fetchone(); conn.close()
        if row: return {"full_name": row[0], "team_leader": row[1]}
    except: pass
    return {"full_name": agent_username, "team_leader": ""}

# ---------------------------------------------------------------------------
# WebSocket Manager
# ---------------------------------------------------------------------------
class ConnectionManager:
    def __init__(self): self.active: List[WebSocket] = []
    async def connect(self, ws: WebSocket):
        await ws.accept(); self.active.append(ws)
        log.info(f"WS connected. Total: {len(self.active)}")
    def disconnect(self, ws: WebSocket):
        if ws in self.active: self.active.remove(ws)
    async def broadcast(self, data: dict):
        dead = []
        for ws in self.active:
            try: await ws.send_json(data)
            except: dead.append(ws)
        for ws in dead:
            if ws in self.active: self.active.remove(ws)

manager = ConnectionManager()

# Run DB migrations on startup
try:
    db_init()
except Exception as e:
    log.warning(f"DB init: {e}")

# ---------------------------------------------------------------------------
# FastAPI
# ---------------------------------------------------------------------------
app = FastAPI(title="Shift Kiosk Server", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

async def verify_api_key(
    request: Request,
    x_api_key: Optional[str] = Header(None),
    token: Optional[str] = Query(None)
):
    # SECURITY: the security middleware has already classified the credential and
    # put the result on request.state. A valid DEVICE TOKEN or a supervisor
    # session is accepted here too, so the new kiosk client does not need the
    # legacy shared key. Everything else is unchanged: the legacy key and the
    # session token keep working exactly as before, which is what keeps the 60
    # installed kiosks alive.
    kind = getattr(request.state, "sec_kind", None)
    if kind in ("device_token", "supervisor"):
        return
    key = x_api_key or token
    if key and (key == API_KEY or _verify_session_token(key)):
        return
    raise HTTPException(status_code=401, detail="Invalid API key")

# ---------------------------------------------------------------------------
# SCHEMA PROBE (independent review, finding 3).
# The new columns are added by sql/001_security_additive.sql. If the code is
# restarted BEFORE that migration runs -- or if the rollback script drops the
# columns while this code is still running -- an unconditional INSERT naming
# them raises and /api/status returns 500, i.e. no kiosk can start a shift.
# So the column set is probed once at startup and the INSERT adapts. Both
# deployment orders are now safe, and the flags have nothing to do with it.
# ---------------------------------------------------------------------------
HAS_STATUS_EXTRA_COLS = False
HAS_ACTOR_COLS = False


def _probe_optional_columns():
    global HAS_STATUS_EXTRA_COLS, HAS_ACTOR_COLS
    try:
        conn = get_conn(); cur = conn.cursor()
        cur.execute("""SELECT
            (SELECT COUNT(*) FROM sys.columns
              WHERE object_id=OBJECT_ID('status_log') AND name IN ('client_version','device_id')),
            (SELECT COUNT(*) FROM sys.columns
              WHERE object_id=OBJECT_ID('manual_actions') AND name IN ('actor_account','actor_role','actor_ip'))""")
        r = cur.fetchone(); conn.close()
        HAS_STATUS_EXTRA_COLS = bool(r and r[0] == 2)
        HAS_ACTOR_COLS = bool(r and r[1] == 3)
    except Exception as exc:
        log.warning("column probe failed, assuming the pre-migration schema: %s", exc)
        HAS_STATUS_EXTRA_COLS = HAS_ACTOR_COLS = False
    log.info("schema probe: status_log extra columns=%s, manual_actions actor columns=%s",
             HAS_STATUS_EXTRA_COLS, HAS_ACTOR_COLS)


_probe_optional_columns()

# ---------------------------------------------------------------------------
# Security layer (additive). Everything it does is governed by [Security] flags
# in server_config.ini; with every flag "off" the server behaves exactly as
# before. See documentation/KIOSK_HARDENING_DEPLOY_NOTE.md.
# ---------------------------------------------------------------------------
import security as _securitypkg
SEC = _securitypkg.install(app, cfg=cfg, get_conn=get_conn, api_key=API_KEY,
                           verify_session_token=_verify_session_token, log=log)


class StatusPayload(BaseModel):
    agent_username: str; agent_hostname: str; status: str
    note: str = ""; timestamp: str; client_version: str = "2.0.0"
    work_location: str = ""
    wic_center_id: Optional[int] = None

class ManualActionPayload(BaseModel):
    agent_id: int; performed_by: str; note: str = ""; work_location: str = ""
    wic_center_id: Optional[int] = None

    # GRC fix (2026-09-15): manual actions must not be recorded under the dashboard's
    # default placeholder "Supervisor" -- a real name is required so manual actions
    # are attributable in the audit log.
    @field_validator("performed_by")
    @classmethod
    def _require_real_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v or v.lower() == "supervisor":
            raise ValueError('performed_by must be a real name, not empty or the default "Supervisor"')
        return v

class AckPayload(BaseModel):
    acked_by: str

    @field_validator("acked_by")
    @classmethod
    def _require_real_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v or v.lower() == "supervisor":
            raise ValueError('acked_by must be a real name, not empty or the default "Supervisor"')
        return v

class WicCenterPayload(BaseModel):
    city: str
    location: str = ""; address: str = ""
    monday: str = ""; tuesday: str = ""; wednesday: str = ""; thursday: str = ""
    friday: str = ""; saturday: str = ""; sunday: str = ""

VALID_STATUSES = {"ON_SHIFT","SICK_LEAVE","OFF","EMERGENCY","AUTO_LOGOUT","PAUSE"}

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/health")
async def health():
    return {"status":"ok","server_time":datetime.now().isoformat()}

@app.get("/api/session")
async def get_session():
    return {"token": _issue_session_token(), "expires_in": SESSION_TTL}

@app.post("/api/status", dependencies=[Depends(verify_api_key)])
async def receive_status(payload: StatusPayload, request: Request):
    if payload.status not in VALID_STATUSES:
        raise HTTPException(400, f"Invalid status: {payload.status}")
    # GRC fix (2026-10-07): an empty/whitespace agent_username must never be
    # accepted. Before this check the request was stored, get_agent_info() matched
    # the active agents whose windows_username is the empty string (12 rows, e.g.
    # ids 201/281) and the event was attributed to a random one of them; an
    # attacker holding a device token could also skip the username half of the
    # device-binding check by sending nothing. EMERGENCY is never rejected
    # (safety first), but a blank username is then resolved to NO agent: the
    # lookup is skipped here and the read queries ignore blank usernames.
    _claimed = (payload.agent_username or "").strip()
    if not _claimed and payload.status != "EMERGENCY":
        raise HTTPException(400, "agent_username must not be empty")
    data = payload.dict()
    if _claimed:
        agent_info = get_agent_info(payload.agent_username)
    else:
        # Blank-username EMERGENCY: record it, attach no agent to it.
        agent_info = {"full_name": "", "team_leader": ""}
    data.update(agent_info)
    # SECURITY: device binding is checked (log-only in shadow) and the
    # server-observed facts are captured. A legitimate legacy request is never
    # rejected here -- check_device_binding only applies when a device token was
    # presented, which no installed kiosk does.
    _dev = getattr(request.state, "sec_device", None)
    _bind = SEC.layer.check_device_binding(_dev, payload.agent_username,
                                           payload.agent_hostname,
                                           SEC.layer.client_ip(request),
                                           status=payload.status)
    if not _bind.allowed:
        raise HTTPException(403, _bind.reason or "device binding mismatch")
    _cv, _did, _ip = SEC.on_status(request, data,
                                   agent_known=bool(agent_info.get("team_leader")) or
                                   agent_info.get("full_name") != payload.agent_username)
    row_id = db_insert_status(data, _ip or "", _cv, _did)
    log.info(f"Status: {payload.agent_username} -> {payload.status}")
    attendance = SEC.scrub_always(db_get_attendance())
    await manager.broadcast({"type":"update","agents":attendance,"stats":db_get_stats()})
    if should_notify(payload.status):
        subj = None
        if payload.status == "AUTO_LOGOUT":
            subj = f"Auto Logout -- {agent_info['full_name']} ({agent_info['team_leader']})"
        elif payload.status == "EMERGENCY":
            subj = f"EMERGENCY -- {agent_info['full_name']} ({agent_info['team_leader']})"
        elif payload.status == "SICK_LEAVE":
            subj = f"Sick Leave -- {agent_info['full_name']} ({agent_info['team_leader']})"
        elif payload.status == "OFF":
            subj = f"Shift Complete -- {agent_info['full_name']} ({agent_info['team_leader']})"
        async def notify():
            t, e = await asyncio.gather(send_teams(data, subj), send_email(data, subj))
            db_update_notification(row_id, t, e)
        asyncio.create_task(notify())
    return {"success":True,"id":row_id}

@app.post("/api/import-agents", dependencies=[Depends(verify_api_key)])
async def import_agents(file: UploadFile = File(...)):
    if not file.filename.endswith('.xlsx'):
        raise HTTPException(400, "Only .xlsx files accepted")
    content = await file.read()
    result = import_agents_from_excel(content)
    log.info(f"Import: inserted={result['inserted']} updated={result['updated']}")
    await manager.broadcast({"type":"agent_imported","data":result})
    return result

@app.get("/api/agents")
async def get_agents(request: Request, tl: Optional[str]=Query(None), active: bool=Query(True)):
    # SECURITY: employee_id / primary_kid / secondary_kid are accepted by Pulse as
    # a complete sign-in (Backend/Services/AuthService.cs:63-86). They are removed
    # for unauthenticated callers.
    # TEAM_LEAD sees only their own team. RTM/DEV unrestricted.
    tl = SEC.tl_of(request) or tl
    return SEC.scrub_for(request, SEC.tl_filter(request, db_get_agents(tl, active)))

class AgentGroupUpdate(BaseModel):
    agent_group: Optional[str] = None

@app.patch("/api/agents/{agent_id}/group", dependencies=[Depends(verify_api_key)])
async def set_agent_group(agent_id: int, body: AgentGroupUpdate):
    """Admin-only reclassification of an agent's group (WIC/VOICE/VWIC/BO or
    NULL for 'Unassigned'). Only this single column is touched; every other
    agent field, status_log and ShiftEntries row is left untouched."""
    grp = (body.agent_group or '').strip().upper() or None
    if grp is not None and grp not in ('WIC', 'VOICE', 'VWIC', 'BO'):
        raise HTTPException(400, "agent_group must be one of WIC, VOICE, VWIC, BO, or empty")
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT id FROM agents WHERE id=?", agent_id)
    if not cur.fetchone():
        conn.close(); raise HTTPException(404, f"Agent {agent_id} not found")
    cur.execute("UPDATE agents SET agent_group=?, updated_at=GETDATE() WHERE id=?", grp, agent_id)
    conn.commit(); conn.close()
    return {"agent_id": agent_id, "agent_group": grp}

@app.get("/api/teams")
async def get_teams(request: Request):
    _tl = SEC.tl_of(request)
    teams = db_get_teams()
    return [t for t in teams if t == _tl] if _tl else teams

@app.get("/api/attendance")
async def get_attendance(request: Request, date: Optional[str]=Query(None), tl: Optional[str]=Query(None)):
    try:
        tl = SEC.tl_of(request) or tl
        return SEC.scrub_for(request, SEC.tl_filter(request, db_get_attendance(date, tl)))
    except Exception as e:
        log.error(f"get_attendance error: {e}")
        return []

@app.post("/api/manual-checkin", dependencies=[Depends(verify_api_key)])
async def manual_checkin(payload: ManualActionPayload, request: Request = None):
    # SECURITY: performed_by keeps its column and meaning (db_get_audit_log reads
    # it, server.py:490-496) but is filled FROM THE SESSION when a supervisor is
    # authenticated, next to the server-observed account/role/ip.
    _pb, _acct, _role, _ip = SEC.actor_for(request, payload.performed_by) if request         else (payload.performed_by, None, None, None)
    if _pb:
        payload = payload.copy(update={"performed_by": _pb})
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT full_name, windows_username, team_leader FROM agents WHERE id=? AND active=1", payload.agent_id)
    agent = cur.fetchone()
    if not agent: raise HTTPException(404, "Agent not found")
    full_name, win_usr, tl = agent
    note = f"Manual check-in by {payload.performed_by} / Manuell durch {payload.performed_by}"
    cur.execute("""INSERT INTO status_log (agent_username,agent_hostname,status,note,agent_timestamp,agent_id,work_location,wic_center_id)
                   VALUES (?,?,?,?,?,?,?,?)""",
                win_usr or full_name, 'MANUAL', 'ON_SHIFT', note, datetime.now(),
                payload.agent_id, payload.work_location, payload.wic_center_id)
    if HAS_ACTOR_COLS:
        cur.execute("""INSERT INTO manual_actions (agent_id,action,performed_by,note,
                                                   actor_account,actor_role,actor_ip)
                       VALUES (?,?,?,?,?,?,?)""",
                    payload.agent_id, 'MANUAL_CHECKIN', payload.performed_by, note,
                    _acct, _role, _ip)
    else:
        cur.execute("INSERT INTO manual_actions (agent_id,action,performed_by,note) VALUES (?,?,?,?)",
                    payload.agent_id, 'MANUAL_CHECKIN', payload.performed_by, note)
    conn.commit(); conn.close()
    log.info(f"Manual checkin: {full_name} by {payload.performed_by}")
    attendance = SEC.scrub_always(db_get_attendance())
    await manager.broadcast({"type":"manual_action","data":{"agent_id":payload.agent_id,"action":"MANUAL_CHECKIN"},"agents":attendance,"stats":db_get_stats()})
    return {"success":True}

@app.post("/api/manual-logout", dependencies=[Depends(verify_api_key)])
async def manual_logout(payload: ManualActionPayload, request: Request = None):
    _pb, _acct, _role, _ip = SEC.actor_for(request, payload.performed_by) if request         else (payload.performed_by, None, None, None)
    if _pb:
        payload = payload.copy(update={"performed_by": _pb})
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT full_name, windows_username, team_leader FROM agents WHERE id=? AND active=1", payload.agent_id)
    agent = cur.fetchone()
    if not agent: raise HTTPException(404, "Agent not found")
    full_name, win_usr, tl = agent
    note = f"Manual logout by {payload.performed_by} / Manuell durch {payload.performed_by}"
    cur.execute("""INSERT INTO status_log (agent_username,agent_hostname,status,note,agent_timestamp,agent_id)
                   VALUES (?,?,?,?,?,?)""", win_usr or full_name, 'MANUAL', 'OFF', note, datetime.now(), payload.agent_id)
    if HAS_ACTOR_COLS:
        cur.execute("""INSERT INTO manual_actions (agent_id,action,performed_by,note,
                                                   actor_account,actor_role,actor_ip)
                       VALUES (?,?,?,?,?,?,?)""",
                    payload.agent_id, 'MANUAL_LOGOUT', payload.performed_by, note,
                    _acct, _role, _ip)
    else:
        cur.execute("INSERT INTO manual_actions (agent_id,action,performed_by,note) VALUES (?,?,?,?)",
                    payload.agent_id, 'MANUAL_LOGOUT', payload.performed_by, note)
    conn.commit(); conn.close()
    log.info(f"Manual logout: {full_name} by {payload.performed_by}")
    attendance = SEC.scrub_always(db_get_attendance())
    await manager.broadcast({"type":"manual_action","data":{"agent_id":payload.agent_id,"action":"MANUAL_LOGOUT"},"agents":attendance,"stats":db_get_stats()})
    return {"success":True}

@app.post("/api/emergency/ack/{status_log_id}", dependencies=[Depends(verify_api_key)])
async def ack_emergency(status_log_id: int, payload: AckPayload, request: Request = None):
    # SECURITY: forward `request` so manual_logout's SEC.actor_for() can resolve
    # the real authenticated actor (once supervisor accounts are in use) instead
    # of silently falling back to the client-claimed acked_by with no identity
    # check attached (request was previously dropped on this internal call).
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""UPDATE status_log SET emergency_acked=1, emergency_acked_by=?, emergency_acked_at=GETDATE()
                   WHERE id=?""", payload.acked_by, status_log_id)
    cur.execute("SELECT agent_id FROM status_log WHERE id=?", status_log_id)
    row = cur.fetchone()
    conn.commit(); conn.close()
    if row and row[0]:
        manual_payload = ManualActionPayload(agent_id=row[0], performed_by=payload.acked_by, note="Emergency acknowledged")
        await manual_logout(manual_payload, request=request)
    log.info(f"Emergency acked: id={status_log_id} by {payload.acked_by}")
    attendance = SEC.scrub_always(db_get_attendance())
    await manager.broadcast({"type":"emergency_acked","data":{"id":status_log_id,"acked_by":payload.acked_by},"agents":attendance,"stats":db_get_stats()})
    data = {"agent_username":"","status":"EMERGENCY_ACKED","timestamp":datetime.now().isoformat(),
            "note":f"Acknowledged by {payload.acked_by}","full_name":"","team_leader":""}
    asyncio.create_task(send_teams(data, f"Emergency Acknowledged by {payload.acked_by}"))
    return {"success":True}

@app.get("/api/audit-log", dependencies=[Depends(verify_api_key)])
async def get_audit_log(request: Request):
    return SEC.tl_filter(request, db_get_audit_log())

@app.get("/api/history", dependencies=[Depends(verify_api_key)])
async def get_history(request: Request, date: Optional[str]=Query(None), status: Optional[str]=Query(None)):
    return SEC.tl_filter(request, db_get_history(date, status))

@app.get("/api/stats", dependencies=[Depends(verify_api_key)])
async def get_stats(): return db_get_stats()

@app.get("/api/summary", dependencies=[Depends(verify_api_key)])
async def get_summary(
    request: Request,
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    tl:        Optional[str] = Query(None),
    group:     Optional[str] = Query(None),
):
    mon, today = _iso_week_bounds()
    tl = SEC.tl_of(request) or tl
    return SEC.tl_filter(request, db_get_shift_summary(date_from or mon, date_to or today, tl, group))

@app.get("/api/export/csv", dependencies=[Depends(verify_api_key)])
async def export_csv(request: Request, date: Optional[str]=Query(None), status: Optional[str]=Query(None)):
    rows = SEC.tl_filter(request, db_get_history(date, status))
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=rows[0].keys())
        w.writeheader(); w.writerows(rows)
    out.seek(0)
    fn = f"shift_export_{date or 'all'}_{status or 'all'}.csv"
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition":f"attachment; filename={fn}"})

@app.get("/api/export/attendance/csv", dependencies=[Depends(verify_api_key)])
async def export_attendance_csv(request: Request, tl: Optional[str]=Query(None), group: Optional[str]=Query(None)):
    tl = SEC.tl_of(request) or tl
    rows = SEC.tl_filter(request, db_get_attendance(filter_tl=tl, filter_group=group))
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=rows[0].keys())
        w.writeheader(); w.writerows(rows)
    out.seek(0)
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition":"attachment; filename=attendance.csv"})

@app.get("/api/export/summary/csv", dependencies=[Depends(verify_api_key)])
async def export_summary_csv(
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    tl:        Optional[str] = Query(None),
    group:     Optional[str] = Query(None),
    lang:      str           = Query('de'),
):
    mon, today = _iso_week_bounds()
    rows = db_get_shift_summary(date_from or mon, date_to or today, tl, group)
    sep = ';' if lang == 'de' else ','
    _H = {
        'de': ['Datum', 'Name', 'Teamleiter', 'Gruppe', 'Anmeldung', 'Abmeldung', 'Stunden', 'Anmerkung'],
        'en': ['Date', 'Full Name', 'Team Leader', 'Group', 'Login', 'Logout', 'Hours', 'Remark'],
    }.get(lang, ['Datum', 'Name', 'Teamleiter', 'Gruppe', 'Anmeldung', 'Abmeldung', 'Stunden', 'Anmerkung'])
    _R = {
        'de': {'normal': 'Normal', 'auto': 'Auto-Abmeldung', 'ongoing': 'laufend'},
        'en': {'normal': 'Normal', 'auto': 'Auto Logout', 'ongoing': 'ongoing'},
    }.get(lang, {'normal': 'Normal', 'auto': 'Auto-Abmeldung', 'ongoing': 'laufend'})
    def _fmt_time(s):
        if not s: return ''
        return str(s)[11:16]
    def _fmt_hours(mins):
        if mins is None: return ''
        m = int(mins); return f"{m // 60}h {m % 60}m"
    out = io.StringIO()
    w = csv.writer(out, delimiter=sep)
    w.writerow(_H)
    for r in rows:
        remark = _R['ongoing'] if r.get('is_ongoing') else (_R['auto'] if r.get('was_auto_logout') else _R['normal'])
        logout_val = _R['ongoing'] if r.get('is_ongoing') else _fmt_time(r.get('shift_end'))
        w.writerow([
            r.get('work_date', ''),
            r.get('full_name') or r.get('agent_username', ''),
            r.get('team_leader', ''),
            r.get('agent_group') or '',
            _fmt_time(r.get('shift_start')),
            logout_val,
            _fmt_hours(r.get('duration_minutes')),
            remark,
        ])
    out.seek(0)
    fn = f"shift_summary_{date_from or mon}_{date_to or today}.csv"
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/agents/export/csv", dependencies=[Depends(verify_api_key)])
async def export_agents_csv(request: Request, tl: Optional[str]=Query(None), active: bool=Query(True)):
    tl = SEC.tl_of(request) or tl
    rows = SEC.tl_filter(request, db_get_agents(tl, active))
    _LABELS = {
        "id": "ID",
        "first_name": "First Name / Vorname",
        "last_name": "Last Name / Nachname",
        "full_name": "Full Name / Name",
        "team_leader": "Team Leader / TL",
        "employee_id": "Employee ID / Mitarb.-Nr.",
        "windows_username": "Windows Username / Benutzername",
        "location": "Location / Standort",
        "engagement": "Engagement / Einsatz",
        "agent_group": "Group / Gruppe",
        "active": "Active / Aktiv",
        "created_at": "Created / Erstellt",
        "updated_at": "Updated / Aktualisiert",
    }
    out = io.StringIO()
    if rows:
        relabeled = [{_LABELS.get(k, k): v for k, v in r.items()} for r in rows]
        w = csv.DictWriter(out, fieldnames=relabeled[0].keys())
        w.writeheader(); w.writerows(relabeled)
    out.seek(0)
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition": "attachment; filename=agents.csv"})

@app.get("/api/wic-centers", dependencies=[Depends(verify_api_key)])
async def get_wic_centers():
    return db_get_wic_centers()

@app.post("/api/wic-centers", dependencies=[Depends(verify_api_key)])
async def create_wic_center(payload: WicCenterPayload):
    conn = get_conn(); cur = conn.cursor()
    cur.execute(
        "INSERT INTO wic_centers (city,location,address,monday,tuesday,wednesday,thursday,friday,saturday,sunday) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        payload.city, payload.location, payload.address,
        payload.monday, payload.tuesday, payload.wednesday,
        payload.thursday, payload.friday, payload.saturday, payload.sunday)
    conn.commit(); conn.close()
    log.info(f"WIC center created: {payload.city}")
    return {"success": True}

@app.put("/api/wic-centers/{wic_id}", dependencies=[Depends(verify_api_key)])
async def update_wic_center(wic_id: int, payload: WicCenterPayload):
    conn = get_conn(); cur = conn.cursor()
    cur.execute(
        "UPDATE wic_centers SET city=?,location=?,address=?,monday=?,tuesday=?,wednesday=?,"
        "thursday=?,friday=?,saturday=?,sunday=? WHERE id=?",
        payload.city, payload.location, payload.address,
        payload.monday, payload.tuesday, payload.wednesday,
        payload.thursday, payload.friday, payload.saturday, payload.sunday, wic_id)
    conn.commit(); conn.close()
    log.info(f"WIC center updated: id={wic_id}")
    return {"success": True}

@app.delete("/api/wic-centers/{wic_id}", dependencies=[Depends(verify_api_key)])
async def delete_wic_center(wic_id: int):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("UPDATE wic_centers SET active=0 WHERE id=?", wic_id)
    conn.commit(); conn.close()
    log.info(f"WIC center soft-deleted: id={wic_id}")
    return {"success": True}

# ---------------------------------------------------------------------------
# Pulse "Kiosk Tools" admin endpoints (service-token only)
# ---------------------------------------------------------------------------
# Two server-side endpoints behind Pulse's "Kiosk Tools" page (GSDDashboard_secure).
# They are the HTTP twins of the local admin tools (tools/NOVI_AGENT.bat ->
# new_agent.ps1 -> admin_cli.py agent create, and tools/build_kiosk_package.ps1 ->
# admin_cli.py device enroll). They are reachable ONLY with the Pulse service device
# token (hostname "pulse-backend", enrolled by
# tools/admin_cli.py device enroll --hostname pulse-backend) -- the same token Pulse
# already sends as X-Device-Token for /api/attendance and /api/agents. They are never
# reachable from a kiosk or a browser: the token lives only in Pulse's backend
# configuration (Kiosk:ServiceToken).
#
# SECURITY: the enrolled device token is returned ONCE and is never logged. Only its
# SHA-256 hash is stored (sec_devices.token_hash); the observation middleware logs
# device_id/method/path, never the token or the request body.
PULSE_SERVICE_HOSTNAME = "pulse-backend"


def _is_pulse_service(request: Request) -> bool:
    try:
        if getattr(request.state, "sec_kind", None) != "device_token":
            return False
        dev = getattr(request.state, "sec_device", None) or {}
        return (dev.get("hostname") or "").strip().lower() == PULSE_SERVICE_HOSTNAME
    except Exception:
        return False


async def require_pulse_service(request: Request):
    if not _is_pulse_service(request):
        raise HTTPException(status_code=403, detail="Pulse service token required")


class CreateAgentBody(BaseModel):
    windows_username: str
    first_name: str
    last_name: str
    team_leader: str
    agent_group: str
    employee_id: Optional[str] = None
    engagement: Optional[str] = None
    infosys_email: Optional[str] = None
    eon_email: Optional[str] = None
    wic_centers: List[int] = []

    @field_validator("windows_username")
    @classmethod
    def _validate_username(cls, v: str) -> str:
        v = (v or "").strip().strip('"').strip()
        if not v:
            raise ValueError("windows_username is required")
        if any(ch in v for ch in " \t,;"):
            raise ValueError("exactly one windows_username is allowed")
        return v.upper()

    @field_validator("agent_group")
    @classmethod
    def _validate_group(cls, v: str) -> str:
        v = (v or "").strip().upper()
        if v not in ("WIC", "VOICE", "VWIC", "BO"):
            raise ValueError("agent_group must be one of WIC, VOICE, VWIC, BO")
        return v


class EnrollDeviceBody(BaseModel):
    hostname: str

    @field_validator("hostname")
    @classmethod
    def _validate_hostname(cls, v: str) -> str:
        v = (v or "").strip().strip('"').strip().upper()
        if not v:
            raise ValueError("hostname is required")
        if not re.match(r"^(?![0-9]+$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,13}[A-Za-z0-9])?$", v):
            raise ValueError("hostname must be a single Windows computer name")
        return v


@app.post("/api/admin/create-agent", dependencies=[Depends(require_pulse_service)])
async def admin_create_agent(body: CreateAgentBody):
    username = body.windows_username
    conn = get_conn(); cur = conn.cursor()
    try:
        cur.execute("SELECT id, active FROM agents WHERE windows_username = ?", username)
        existing = cur.fetchone()
        if existing:
            raise HTTPException(status_code=409,
                detail=f"windows_username {username} already exists (agents.id={existing[0]})")
        cur.execute(
            """INSERT INTO agents (first_name, last_name, team_leader, employee_id,
                                   windows_username, location, engagement, active,
                                   created_at, updated_at, primary_kid, secondary_kid,
                                   infosys_email, eon_email, wic_location, agent_group)
               OUTPUT INSERTED.id
               VALUES (?,?,?,?,?,?,?,1,GETDATE(),GETDATE(),?,?,?,?,?,?)""",
            body.first_name.strip(), body.last_name.strip(), body.team_leader.strip(),
            (body.employee_id or "").strip() or None,
            username, "", (body.engagement or "").strip() or "",
            username, None, body.infosys_email, body.eon_email, None, body.agent_group)
        new_id = cur.fetchone()[0]
        roles_created = 0
        for wic_id in body.wic_centers or []:
            cur.execute("SELECT id FROM wic_centers WHERE id=? AND active=1", wic_id)
            if not cur.fetchone():
                continue
            cur.execute("""SELECT COUNT(*) FROM wic_agent_roles
                            WHERE wic_center_id=? AND agent_id=? AND role='MAIN'""",
                        wic_id, new_id)
            if cur.fetchone()[0] == 0:
                cur.execute("""INSERT INTO wic_agent_roles (wic_center_id, agent_id, role, active)
                               VALUES (?,?,?,1)""", wic_id, new_id, "MAIN")
                roles_created += 1
        conn.commit()
    except HTTPException:
        conn.close()
        raise
    except Exception:
        try: conn.rollback()
        except Exception: pass
        conn.close()
        raise
    conn.close()
    log.info("Pulse Kiosk Tools: agent created id=%s username=%s group=%s wic_roles=%s",
             new_id, username, body.agent_group, roles_created)
    return {"success": True, "agent_id": new_id, "windows_username": username,
            "wic_roles_created": roles_created}


@app.post("/api/admin/enroll-device", dependencies=[Depends(require_pulse_service)])
async def admin_enroll_device(body: EnrollDeviceBody):
    hostname = body.hostname
    device_id = _securitypkg.crypto.random_token(12)
    token = _securitypkg.crypto.random_token(32)
    conn = get_conn(); cur = conn.cursor()
    cur.execute(
        """INSERT INTO sec_devices (device_id, hostname, token_hash, created_by, note)
           SELECT ?,?,?,?,?
            WHERE NOT EXISTS (SELECT 1 FROM sec_devices WITH (UPDLOCK, HOLDLOCK)
                               WHERE UPPER(hostname) = UPPER(?) AND revoked_at IS NULL)""",
        device_id, hostname, _securitypkg.crypto.sha256_hex(token),
        "pulse-backend", "Pulse Kiosk Tools", hostname)
    inserted = cur.rowcount
    conn.commit(); conn.close()
    if inserted != 1:
        raise HTTPException(status_code=409,
            detail=f"hostname {hostname} already has an active device")
    try:
        SEC.store.auth_event("device_enrol", username="pulse-backend",
                             detail=f"device_id={device_id} hostname={hostname}")
    except Exception:
        pass
    legacy_key_fingerprint = _securitypkg.crypto.sha256_hex(API_KEY)
    log.info("Pulse Kiosk Tools: device enrolled device_id=%s hostname=%s",
             device_id, hostname)
    return {"device_id": device_id, "device_token": token, "hostname": hostname,
            "legacy_key_fingerprint": legacy_key_fingerprint}

@app.get("/api/wic-coverage", dependencies=[Depends(verify_api_key)])
async def get_wic_coverage(request: Request, date: str = Query(...), wic_id: int = Query(...)):
    result = db_get_wic_coverage(date, wic_id)
    if result is None: raise HTTPException(404, "WIC center not found")
    # The payload is a dict with an agent list; scope the list, keep the shape.
    if isinstance(result, dict):
        for key in ("agents", "rows"):
            if isinstance(result.get(key), list):
                result[key] = SEC.tl_filter(request, result[key])
    elif isinstance(result, list):
        result = SEC.tl_filter(request, result)
    return result

@app.get("/api/wic-agents", dependencies=[Depends(verify_api_key)])
async def get_wic_agents(request: Request):
    return SEC.tl_filter(request, db_get_wic_agents())

@app.get("/api/agent-lookup", dependencies=[Depends(verify_api_key)])
async def agent_lookup(username: str = Query(...)):
    """Resolve a Windows username to an agent_id. Called once at kiosk startup."""
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT id FROM agents WHERE windows_username=? AND active=1", username)
    row = cur.fetchone(); conn.close()
    if not row:
        raise HTTPException(404, f"No active agent found for username: {username}")
    return {"agent_id": row[0]}

@app.get("/api/shift-status", dependencies=[Depends(verify_api_key)])
async def get_shift_status(username: str = Query(...)):
    """GRC fix: called by the kiosk at process start. Tells it whether an open shift
    already exists for today for this username (so it can resume Phase2 instead of
    showing Phase1 again after a Windows Update restart) and the real shift start time
    (so the 9h AUTO_LOGOUT timer can be based on it instead of process start)."""
    return db_get_shift_status(username)

@app.get("/api/agent-location-options", dependencies=[Depends(verify_api_key)])
async def get_agent_location_options(agent_id: int = Query(...)):
    """Return WIC center options for a given agent. Always returns home_office_allowed=true."""
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""
        SELECT war.wic_center_id, wc.city, war.role
        FROM wic_agent_roles war
        JOIN wic_centers wc ON wc.id = war.wic_center_id
        WHERE war.agent_id = ? AND war.active = 1 AND wc.active = 1
        ORDER BY CASE war.role WHEN 'MAIN' THEN 1 WHEN 'BACKUP' THEN 2 WHEN 'REGIONAL' THEN 3 ELSE 4 END, wc.city
    """, agent_id)
    rows = cur.fetchall(); conn.close()
    return {
        "home_office_allowed": True,
        "wic_centers": [{"id": r[0], "name": r[1], "role": r[2]} for r in rows]
    }

@app.get("/api/today-holiday")
async def get_today_holiday():
    import urllib.request, json as _json
    _today = berlin_today()
    today = _today.isoformat()
    try:
        year = _today.year
        def _fetch():
            # TEST FENCE: this is a server-side call into the Pulse backend, which
            # reads the LIVE Pulse database. It must be redirectable or a test
            # instance silently touches production. Default is unchanged.
            _hsrc = cfg["Server"].get("holiday_source_url", "http://localhost:5000").rstrip("/")
            if not _hsrc:
                # No source configured: return an EMPTY LIST, because the caller
                # iterates this value. Returning a dict here made the caller raise
                # AttributeError on every call (independent review, finding 10).
                return []
            with urllib.request.urlopen(f"{_hsrc}/api/publicholidays?year={year}", timeout=3) as resp:
                return _json.loads(resp.read())
        holidays = await asyncio.to_thread(_fetch)
        for h in holidays:
            if h.get("date") == today and h.get("isNational"):
                return {"holiday": True, "name": h["name"], "date": today}
    except Exception as e:
        log.warning(f"today-holiday: {e}")
    return {"holiday": False, "name": "", "date": today}

@app.get("/api/wic-coverage/export/xlsx", dependencies=[Depends(verify_api_key)])
async def export_wic_coverage_xlsx(date: str = Query(...), wic_id: int = Query(...)):
    result = db_get_wic_coverage(date, wic_id)
    if result is None: raise HTTPException(404, "WIC center not found")
    from openpyxl.styles import PatternFill
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "WIC Coverage"
    ws.append(["Full Name / Name","Team Leader / TL","Check-in / Einchecken",
               "Check-out / Abmelden","WIC Open / WIC Oeffnung",
               "WIC Close / WIC Schliessung","Covered / Abgedeckt"])
    green = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    red   = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    for a in result["agents"]:
        ws.append([a["full_name"], a["team_leader"],
                   a["checkin_time"] or "", a["checkout_time"] or "",
                   a["wic_open"], a["wic_close"],
                   "YES / JA" if a["covered"] else "NO / NEIN"])
        fill = green if a["covered"] else red
        for cell in ws[ws.max_row]: cell.fill = fill
    out = io.BytesIO(); wb.save(out); out.seek(0)
    fn = f"WIC_Coverage_{date}.xlsx"
    return StreamingResponse(out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/worked-report/xlsx", dependencies=[Depends(verify_api_key)])
async def export_worked_report_xlsx(lang: str = Query('de')):
    from openpyxl.styles import Font
    conn = get_conn(); cur = conn.cursor()
    cur.execute(f"""
        SELECT
          COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, agent_timestamp) >= {BERLIN_NOW_DATE_SQL}
                              THEN agent_username END),
          COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, agent_timestamp) >= DATEADD(DAY,-7,{BERLIN_NOW_DATE_SQL})
                              THEN agent_username END),
          COUNT(DISTINCT agent_username)
        FROM status_log
        WHERE status='ON_SHIFT'
        AND TRY_CONVERT(datetime2, agent_timestamp) >= DATEADD(DAY,-14,{BERLIN_NOW_DATE_SQL})
    """)
    r = cur.fetchone()
    today_n, d7_n, d14_n = r[0], r[1], r[2]
    cur.execute(f"""
        SELECT sl.agent_username,
               MAX(COALESCE(a.full_name, sl.agent_username)) AS full_name,
               MAX(COALESCE(a.team_leader, '')) AS team_leader,
               COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, sl.agent_timestamp) >= {BERLIN_NOW_DATE_SQL}
                                   THEN CAST(TRY_CONVERT(datetime2, sl.agent_timestamp) AS DATE) END),
               COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, sl.agent_timestamp) >= DATEADD(DAY,-7,{BERLIN_NOW_DATE_SQL})
                                   THEN CAST(TRY_CONVERT(datetime2, sl.agent_timestamp) AS DATE) END),
               COUNT(DISTINCT CAST(TRY_CONVERT(datetime2, sl.agent_timestamp) AS DATE))
        FROM status_log sl
        LEFT JOIN agents a ON (sl.agent_username = a.windows_username OR sl.agent_id = a.id)
        WHERE sl.status='ON_SHIFT'
        AND TRY_CONVERT(datetime2, sl.agent_timestamp) >= DATEADD(DAY,-14,{BERLIN_NOW_DATE_SQL})
        GROUP BY sl.agent_username
        ORDER BY sl.agent_username
    """)
    detail = cur.fetchall()
    conn.close()
    _L = {
        'de': {'period':'Zeitraum','worked':'Agenten gearbeitet',
               'today':'Heute','last7':'Letzte 7 Tage','last14':'Letzte 14 Tage',
               'agent':'Agent','name':'Name','tl':'Teamleiter'},
        'en': {'period':'Period','worked':'Agents worked',
               'today':'Today','last7':'Last 7 Days','last14':'Last 14 Days',
               'agent':'Agent','name':'Full Name','tl':'Team Leader'},
    }.get(lang, {}).copy() or {'period':'Zeitraum','worked':'Agenten gearbeitet',
               'today':'Heute','last7':'Letzte 7 Tage','last14':'Letzte 14 Tage',
               'agent':'Agent','name':'Name','tl':'Teamleiter'}
    bold = Font(bold=True)
    wb = openpyxl.Workbook()
    ws1 = wb.active; ws1.title = "Summary"
    ws1.append([_L['period'], _L['worked']])
    for cell in ws1[1]: cell.font = bold
    ws1.append([_L['today'], today_n])
    ws1.append([_L['last7'], d7_n])
    ws1.append([_L['last14'], d14_n])
    ws2 = wb.create_sheet("Detail 14d")
    ws2.append([_L['agent'], _L['name'], _L['tl'],
                _L['today'], _L['last7'], _L['last14']])
    for cell in ws2[1]: cell.font = bold
    for row in detail:
        ws2.append([row[0], row[1] or "", row[2] or "", row[3], row[4], row[5]])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    fn = f"Worked_Report_{berlin_today().isoformat()}.xlsx"
    return StreamingResponse(out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/worked-report", dependencies=[Depends(verify_api_key)])
async def get_worked_report(
    request: Request,
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    tl:        Optional[str] = Query(None),
    group:     Optional[str] = Query(None),
):
    mon, today = _iso_week_bounds()
    tl = SEC.tl_of(request) or tl
    return SEC.tl_filter(request, db_get_worked_report(date_from or mon, date_to or today, tl, group))

@app.get("/api/worked-report/csv", dependencies=[Depends(verify_api_key)])
async def export_worked_report_csv(
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    tl:        Optional[str] = Query(None),
    group:     Optional[str] = Query(None),
    lang:      str           = Query('de'),
):
    mon, today = _iso_week_bounds()
    rows = db_get_worked_report(date_from or mon, date_to or today, tl, group)
    sep = ';' if lang == 'de' else ','
    _H = {
        'de': ['Name', 'Teamleiter', 'Gruppe', 'Arbeitstage', 'Gesamtstunden', '\xd8 Stunden/Tag', 'Auto-Abmeldungen'],
        'en': ['Full Name', 'Team Leader', 'Group', 'Days Worked', 'Total Hours', 'Avg Hours/Day', 'Auto-Logouts'],
    }.get(lang, ['Name', 'Teamleiter', 'Gruppe', 'Arbeitstage', 'Gesamtstunden', '\xd8 Stunden/Tag', 'Auto-Abmeldungen'])
    out = io.StringIO()
    w = csv.writer(out, delimiter=sep)
    w.writerow(_H)
    for r in rows:
        w.writerow([
            r.get('full_name') or r.get('agent_username', ''),
            r.get('team_leader', ''),
            r.get('agent_group') or '',
            r.get('days_worked', 0),
            r.get('total_hours', 0),
            r.get('avg_hours_day', 0),
            r.get('auto_logouts', 0),
        ])
    out.seek(0)
    fn = f"worked_report_{date_from or mon}_{date_to or today}.csv"
    return StreamingResponse(io.BytesIO(out.getvalue().encode('utf-8-sig')),
        media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/logout-audit", dependencies=[Depends(verify_api_key)])
async def get_logout_audit(
    request: Request,
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    type:      str           = Query('all'),
):
    _today = berlin_today()
    today = _today.isoformat()
    thirty_ago = (_today - timedelta(days=30)).isoformat()
    return SEC.tl_filter(request, db_get_logout_audit(date_from or thirty_ago, date_to or today, type))

@app.get("/api/logout-audit/csv", dependencies=[Depends(verify_api_key)])
async def export_logout_audit_csv(
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    type:      str           = Query('all'),
    lang:      str           = Query('de'),
):
    _today = berlin_today()
    today = _today.isoformat()
    thirty_ago = (_today - timedelta(days=30)).isoformat()
    rows = db_get_logout_audit(date_from or thirty_ago, date_to or today, type)
    is_de = lang == 'de'
    _TL = {'SELF': ('Selbst','Self'), 'MANUAL': ('Manuell','Manual'),
           'AUTO': ('Automatisch','Automatic'), 'OPEN': ('Offen','Open')}
    def _fmt_dt(s):
        if not s: return ''
        try: return str(s)[:16].replace('T', ' ')
        except: return str(s)
    def _fmt_min(m):
        if m is None: return ''
        return f"{int(m)//60}h {int(m)%60}m"
    def _lbl(k): return _TL.get(k or '', ('',''))[0 if is_de else 1]
    def _bool(v): return ('Ja' if v else 'Nein') if is_de else ('Yes' if v else 'No')
    hdrs = (['Datum','Name','Team Leader','WIC','Anmeldung','Abmeldung','Stunden','Abmeldeart','Geschlossen von','Über Grenzwert']
            if is_de else
            ['Date','Name','Team Leader','WIC','Check-in','Check-out','Hours','Logout Type','Closed By','Over Threshold'])
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(hdrs)
    for r in rows:
        w.writerow([r.get('date',''), r.get('full_name',''), r.get('team_leader',''), r.get('wic_center',''),
                    _fmt_dt(r.get('check_in','')), _fmt_dt(r.get('check_out','')),
                    _fmt_min(r.get('minutes_worked')), _lbl(r.get('logout_type','')),
                    r.get('closed_by','') or '', _bool(r.get('over_threshold'))])
    out.seek(0)
    return StreamingResponse(io.BytesIO(out.getvalue().encode('utf-8-sig')),
        media_type='text/csv', headers={"Content-Disposition": "attachment; filename=logout-audit.csv"})

@app.get("/api/logout-audit/xlsx", dependencies=[Depends(verify_api_key)])
async def export_logout_audit_xlsx(
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    type:      str           = Query('all'),
    lang:      str           = Query('de'),
):
    _today = berlin_today()
    today = _today.isoformat()
    thirty_ago = (_today - timedelta(days=30)).isoformat()
    rows = db_get_logout_audit(date_from or thirty_ago, date_to or today, type)
    is_de = lang == 'de'
    _TL = {'SELF': ('Selbst','Self'), 'MANUAL': ('Manuell','Manual'),
           'AUTO': ('Automatisch','Automatic'), 'OPEN': ('Offen','Open')}
    def _fmt_dt(s):
        if not s: return ''
        try: return str(s)[:16].replace('T', ' ')
        except: return str(s)
    def _fmt_min(m):
        if m is None: return ''
        return f"{int(m)//60}h {int(m)%60}m"
    def _lbl(k): return _TL.get(k or '', ('',''))[0 if is_de else 1]
    def _bool(v): return ('Ja' if v else 'Nein') if is_de else ('Yes' if v else 'No')
    hdrs = (['Datum','Name','Team Leader','WIC','Anmeldung','Abmeldung','Stunden','Abmeldeart','Geschlossen von','Über Grenzwert']
            if is_de else
            ['Date','Name','Team Leader','WIC','Check-in','Check-out','Hours','Logout Type','Closed By','Over Threshold'])
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook(); ws_xl = wb.active
    ws_xl.title = 'Abmelde-Prüfung' if is_de else 'Logout Audit'
    ws_xl.append(hdrs)
    for cell in ws_xl[1]: cell.font = Font(bold=True)
    for r in rows:
        ws_xl.append([r.get('date',''), r.get('full_name',''), r.get('team_leader',''), r.get('wic_center',''),
                      _fmt_dt(r.get('check_in','')), _fmt_dt(r.get('check_out','')),
                      _fmt_min(r.get('minutes_worked')), _lbl(r.get('logout_type','')),
                      r.get('closed_by','') or '', _bool(r.get('over_threshold'))])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return StreamingResponse(buf,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={"Content-Disposition": "attachment; filename=logout-audit.xlsx"})

@app.get("/api/wic-attendance", dependencies=[Depends(verify_api_key)])
async def get_wic_attendance(
    request: Request,
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    center_id: Optional[int] = Query(None),
):
    _, today = _iso_week_bounds()
    return SEC.tl_filter(request, db_get_wic_attendance(date_from or today, date_to or today, center_id))

@app.get("/api/wic-attendance/csv", dependencies=[Depends(verify_api_key)])
async def export_wic_attendance_csv(
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    center_id: Optional[int] = Query(None),
    lang: str = Query('de'),
):
    _, today = _iso_week_bounds()
    df, dt = date_from or today, date_to or today
    rows = db_get_wic_attendance(df, dt, center_id)
    sep = ';' if lang == 'de' else ','
    ongoing = 'laufend' if lang == 'de' else 'ongoing'
    _H = {
        'de': ['Datum','Name','Teamleiter','WIC-Zentrum','Ankunft','Abgang','Arbeitsstunden','Pause'],
        'en': ['Date','Full Name','Team Leader','WIC Center','Arrival','Departure','Hours Worked','Pause'],
    }.get(lang, ['Datum','Name','Teamleiter','WIC-Zentrum','Ankunft','Abgang','Arbeitsstunden','Pause'])
    def _ft(s):
        if not s: return ''
        try: return str(s)[11:16]
        except: return ''
    def _fh(m):
        if not m: return ''
        m = int(m); return f"{m // 60}h {m % 60}m"
    out = io.StringIO(); w = csv.writer(out, delimiter=sep); w.writerow(_H)
    for r in rows:
        w.writerow([r.get('event_date',''), r.get('full_name',''), r.get('team_leader',''),
                    r.get('center_name',''), _ft(r.get('arrival_ts')),
                    _ft(r.get('departure_ts')) or ongoing,
                    _fh(r.get('worked_minutes')), _fh(r.get('pause_minutes')) or '—'])
    out.seek(0)
    fn = f"wic_attendance_{df}_{dt}.csv"
    return StreamingResponse(io.BytesIO(out.getvalue().encode('utf-8-sig')),
        media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/wic-attendance/xlsx", dependencies=[Depends(verify_api_key)])
async def export_wic_attendance_xlsx(
    date_from: Optional[str] = Query(None),
    date_to:   Optional[str] = Query(None),
    center_id: Optional[int] = Query(None),
    lang: str = Query('de'),
):
    from openpyxl.styles import Font
    _, today = _iso_week_bounds()
    df, dt = date_from or today, date_to or today
    rows = db_get_wic_attendance(df, dt, center_id)
    ongoing = 'laufend' if lang == 'de' else 'ongoing'
    _H = {
        'de': ['Datum','Name','Teamleiter','WIC-Zentrum','Ankunft','Abgang','Arbeitsstunden','Pause'],
        'en': ['Date','Full Name','Team Leader','WIC Center','Arrival','Departure','Hours Worked','Pause'],
    }.get(lang, ['Datum','Name','Teamleiter','WIC-Zentrum','Ankunft','Abgang','Arbeitsstunden','Pause'])
    def _ft(s):
        if not s: return ''
        try: return str(s)[11:16]
        except: return ''
    def _fh(m):
        if not m: return ''
        m = int(m); return f"{m // 60}h {m % 60}m"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'WIC Anwesenheit' if lang == 'de' else 'WIC Attendance'
    ws.append(_H)
    bold = Font(bold=True)
    for cell in ws[1]: cell.font = bold
    for col, w_px in zip('ABCDEFGH', [12,28,20,24,10,10,14,10]):
        ws.column_dimensions[col].width = w_px
    for r in rows:
        ws.append([r.get('event_date',''), r.get('full_name',''), r.get('team_leader',''),
                   r.get('center_name',''), _ft(r.get('arrival_ts')),
                   _ft(r.get('departure_ts')) or ongoing,
                   _fh(r.get('worked_minutes')), _fh(r.get('pause_minutes')) or '—'])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    fn = f"WIC_Attendance_{df}_{dt}.xlsx"
    return StreamingResponse(out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/agents-template")
async def agents_template():
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Agents"
    ws.append(["first_name","last_name","team_leader","employee_id","windows_username","agent_group","active"])
    ws.append(["John","Doe","Maria Schmidt","EMP-0001","john.doe","WIC",1])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    return StreamingResponse(out, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":"attachment; filename=agents_template.xlsx"})

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        # SECURITY: /ws has no per-message credential, so it is always treated as
        # an anonymous caller and identifiers are stripped when the flag enforces.
        attendance = SEC.scrub_always(db_get_attendance())
        await ws.send_json({"type":"initial_state","agents":attendance,"stats":db_get_stats(),"teams":db_get_teams()})
    except WebSocketDisconnect:
        log.info("WS init: client disconnected before initial state was sent")
        manager.disconnect(ws); return
    except Exception as e:
        log.error("WS init: %s", e, exc_info=True)
        manager.disconnect(ws); return
    async def keepalive():
        while True:
            await asyncio.sleep(30)
            try: await ws.send_json({"type":"ping"})
            except: break
    ping = asyncio.create_task(keepalive())
    try:
        while True: await ws.receive_text()
    except Exception: pass  # WebSocketDisconnect (clean close) or ConnectionResetError (WinError 10054)
    finally: ping.cancel(); manager.disconnect(ws)


# ---------------------------------------------------------------------------
# Dashboard HTML
# ---------------------------------------------------------------------------
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Shift Kiosk Dashboard – Infosys E.ON</title>
<style>
:root{
  --surface-page:      11  14  20;--surface-raised:    19  24  34;--surface-sunken:    15  19  27;
  --surface-overlay:   26  33  48;--surface-hover:     26  33  48;--surface-active:    34  42  60;
  --surface-scrim:      0   0   0;
  --border-subtle:     32  40  57;--border-default:    44  53  71;--border-strong:     71  84 103;
  --text-primary:     232 236 243;--text-secondary:   152 162 179;--text-tertiary:    102 112 133;
  --text-disabled:     71  84 103;--text-inverse:      11  14  20;
  --action-solid:     232 236 243;--action-solid-hover:255 255 255;--action-fg:         11  14  20;
  --focus-ring:       132 202 255;
  --brand-eon:        227   0  15;--brand-eon-ink:    255 255 255;
  --st-good-fg:       117 224 167;--st-good-bg:         5  51  33;--st-good-bd:         8  93  58;--st-good-solid:   71 205 137;
  --st-warn-fg:       254 200  75;--st-warn-bg:        78  29   9;--st-warn-bd:       147  55  13;--st-warn-solid:  253 176  34;
  --st-crit-fg:       253 162 155;--st-crit-bg:        85  22  12;--st-crit-bd:       145  32  24;--st-crit-solid:  249 112 102;
  --st-info-fg:       132 202 255;--st-info-bg:        16  42  86;--st-info-bd:        24  73 169;--st-info-solid:   83 162 253;
  --st-neutral-fg:    152 162 179;--st-neutral-bg:     26  33  48;--st-neutral-bd:     44  53  71;--st-neutral-solid:102 112 133;
  --st-muted-fg:      102 112 133;--st-muted-bg:       15  19  27;--st-muted-bd:       32  40  57;--st-muted-solid:   71  84 103;
  --st-learn-fg:      195 181 253;--st-learn-bg:       38  20  90;--st-learn-bd:       89  37 220;--st-learn-solid:  158 119 237;
  --st-good-mid:   12 118  74;--st-warn-mid:  147  85  13;--st-crit-mid:  145  50  42;
  --st-info-mid:   24  92 169;--st-neutral-mid: 62  74  96;--st-muted-mid:  38  46  62;
  --shadow-xs:0 1px 2px rgb(0 0 0/.40);
  --shadow-sm:0 1px 3px rgb(0 0 0/.50),0 1px 2px rgb(0 0 0/.40);
  --shadow-md:0 4px 8px -2px rgb(0 0 0/.55),0 2px 4px -2px rgb(0 0 0/.40);
  --shadow-lg:0 12px 16px -4px rgb(0 0 0/.55),0 4px 6px -2px rgb(0 0 0/.35);
  --shadow-xl:0 20px 24px -4px rgb(0 0 0/.60),0 8px 8px -4px rgb(0 0 0/.40);
  --ease-out:cubic-bezier(.2,.8,.2,1);--dur-fast:120ms;--dur-base:180ms;--dur-slow:240ms;
  --signal-live:34 208 122;
  --brand-accent:0 124 195;
  --nav-surface:14 17 26;--nav-hover:22 27 40;--nav-active:28 33 48;--nav-border:30 36 52;
  --nav-rail:255 255 255;--nav-ink:220 225 238;--nav-muted:130 140 165;--nav-soft:80 88 110;
  --st-wic-fg:103 227 249;--st-wic-bg:11 59 72;--st-wic-bd:14 112 144;--st-wic-solid:34 204 238;
  --font-mono:'Cascadia Mono',Consolas,ui-monospace,monospace;
  --radius-xs:4px;--radius-sm:6px;--radius-md:8px;--radius-lg:12px;--radius-xl:16px;--radius-2xl:20px;
}
body.light{
  --st-wic-fg:14 112 144;--st-wic-bg:236 253 255;--st-wic-bd:165 240 252;--st-wic-solid:6 174 212;
  --surface-page:     247 248 250;--surface-raised:   255 255 255;--surface-sunken:   238 240 244;
  --surface-overlay:  255 255 255;--surface-hover:    244 245 248;--surface-active:   235 238 243;
  --surface-scrim:     16  24  40;
  --border-subtle:    228 231 236;--border-default:   208 213 221;--border-strong:    152 162 179;
  --text-primary:      16  24  40;--text-secondary:    71  84 103;--text-tertiary:    102 112 133;
  --text-disabled:    152 162 179;--text-inverse:     255 255 255;
  --action-solid:      22  24  29;--action-solid-hover: 47  51  60;--action-fg:        255 255 255;
  --focus-ring:        91 141 239;
  --st-good-fg:         6 118  71;--st-good-bg:       236 253 243;--st-good-bd:       171 239 198;--st-good-solid:   18 158  99;
  --st-warn-fg:       181  71   8;--st-warn-bg:       255 250 235;--st-warn-bd:       254 223 137;--st-warn-solid:  247 144   9;
  --st-crit-fg:       180  35  24;--st-crit-bg:       254 243 242;--st-crit-bd:       254 205 202;--st-crit-solid:  240  68  56;
  --st-info-fg:        23  92 211;--st-info-bg:       239 248 255;--st-info-bd:       178 221 255;--st-info-solid:   46 144 250;
  --st-neutral-fg:     71  84 103;--st-neutral-bg:    242 244 247;--st-neutral-bd:    208 213 221;--st-neutral-solid:152 162 179;
  --st-muted-fg:      152 162 179;--st-muted-bg:      248 249 251;--st-muted-bd:      228 231 236;--st-muted-solid:  208 213 221;
  --st-learn-fg:      105  65 198;--st-learn-bg:      244 243 255;--st-learn-bd:      217 214 254;--st-learn-solid:  127  86 217;
  --st-good-mid:  108 233 166;--st-warn-mid:  254 200  75;--st-crit-mid:  253 162 155;
  --st-info-mid:  132 202 255;--st-neutral-mid:208 213 221;--st-muted-mid: 234 236 240;
  --shadow-xs:0 1px 2px rgb(16 24 40/.05);
  --shadow-sm:0 1px 3px rgb(16 24 40/.10),0 1px 2px rgb(16 24 40/.06);
  --shadow-md:0 4px 8px -2px rgb(16 24 40/.10),0 2px 4px -2px rgb(16 24 40/.06);
  --shadow-lg:0 12px 16px -4px rgb(16 24 40/.08),0 4px 6px -2px rgb(16 24 40/.03);
  --shadow-xl:0 20px 24px -4px rgb(16 24 40/.10),0 8px 8px -4px rgb(16 24 40/.04);
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI Variable Text','Segoe UI',system-ui,sans-serif;background:rgb(var(--surface-page));color:rgb(var(--text-primary));font-size:14px;line-height:22px}
body{color-scheme:dark}body.light{color-scheme:light}
button,input,select{font:inherit}
button{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:32px;padding:6px 12px;background:rgb(var(--surface-raised));color:rgb(var(--text-primary));border:1px solid rgb(var(--border-default));border-radius:var(--radius-sm);font-size:12px;line-height:18px;font-weight:500;cursor:pointer;transition:background var(--dur-fast),border-color var(--dur-fast)}
button:hover{background:rgb(var(--surface-hover));border-color:rgb(var(--border-strong))}
button:disabled{opacity:.5;cursor:not-allowed}
:focus-visible{outline:2px solid rgb(var(--focus-ring));outline-offset:2px}
::selection{background:rgb(var(--focus-ring) / .25)}
svg{flex-shrink:0;vertical-align:middle}
table,time,input[type=number]{font-variant-numeric:tabular-nums}
::-webkit-scrollbar{width:6px;height:6px}
::-webkit-scrollbar-thumb{background:rgb(var(--border-default));border-radius:6px}
.app-shell{height:100vh;height:100dvh;display:flex;overflow:hidden}
.app-column{flex:1;min-width:0;display:flex;flex-direction:column}
.topbar{min-height:56px;padding:8px 24px;display:flex;align-items:center;gap:16px;background:rgb(var(--surface-raised) / .80);backdrop-filter:blur(12px);border-bottom:1px solid rgb(var(--border-subtle));z-index:40;flex-shrink:0}
.topbar-title{font-size:16px;line-height:24px;font-weight:600;white-space:nowrap}
.header-right{margin-left:auto;display:flex;align-items:center;gap:8px}
#clock{font-size:13px;color:rgb(var(--text-secondary));white-space:nowrap}
.topbar-divider{height:20px;border-left:1px solid rgb(var(--border-subtle));margin:0 4px}
.page-scroll{flex:1;min-height:0;overflow:auto}
.page-container{max-width:1600px;margin:0 auto;padding:24px}
.page-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:20px}
.page-heading h1{font-size:24px;line-height:32px;font-weight:600;letter-spacing:-.008em}
.page-heading p{color:rgb(var(--text-secondary));font-size:13px;margin-top:4px}
.eyebrow{font-size:11px;line-height:16px;font-weight:600;text-transform:uppercase;letter-spacing:.06em;color:rgb(var(--text-tertiary));margin-bottom:4px}
.connection-state{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:rgb(var(--text-secondary));white-space:nowrap}
.connection-state.reconnecting{color:rgb(var(--st-warn-fg))}
.connection-state.reconnecting .live-dot{background:rgb(var(--st-warn-solid));animation:none}
.counters{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;margin-bottom:20px}
.counter{display:flex;flex-direction:column;align-items:flex-start;gap:8px;padding:16px 20px;border-radius:var(--radius-md);border:1px solid rgb(var(--border-subtle));border-top:3px solid var(--metric-color);background:rgb(var(--surface-raised));text-align:left}
.counter:hover,.la-kpi:hover{background:rgb(var(--surface-hover));border-color:rgb(var(--border-strong));border-top-color:var(--metric-color)}
.counter.active,.la-kpi.active{background:rgb(var(--surface-active));box-shadow:inset 0 0 0 1px rgb(var(--border-strong))}
.counter [id^=cnt-]{font:700 30px/38px var(--font-mono);color:var(--metric-color)}
.counter [data-i18n]{font-size:11px;line-height:16px;font-weight:500;text-transform:uppercase;letter-spacing:.04em;color:rgb(var(--text-tertiary))}
.group-tab .group-tab-label{font-size:11px;line-height:16px;font-weight:500;text-transform:uppercase;letter-spacing:.04em;color:rgb(var(--text-tertiary))}
.group-tab .group-count{font:700 24px/30px var(--font-mono);color:rgb(var(--text-secondary))}
.live-dot{display:inline-block;flex-shrink:0;width:8px;height:8px;border-radius:50%;background:rgb(var(--signal-live));vertical-align:middle;animation:pulse-live 2s infinite}
@keyframes pulse-live{0%,100%{box-shadow:0 0 0 0 rgb(var(--signal-live) / .35)}50%{box-shadow:0 0 0 4px rgb(var(--signal-live) / 0)}}
.seg-ctrl{display:inline-flex;padding:2px;background:rgb(var(--surface-sunken));border:1px solid rgb(var(--border-subtle));border-radius:var(--radius-md);gap:2px}
.seg-btn{background:transparent;border:none;color:rgb(var(--text-secondary));padding:3px 9px;min-height:26px;cursor:pointer;font-size:12px;white-space:nowrap;display:inline-flex;align-items:center;gap:4px}
.seg-btn.active{background:rgb(var(--surface-raised));color:rgb(var(--text-primary));box-shadow:var(--shadow-xs)}
.seg-btn:not(.active):hover{background:rgb(var(--surface-hover));color:rgb(var(--text-primary))}
.c-on{--metric-color:rgb(var(--st-good-solid))}
.c-sick{--metric-color:rgb(var(--st-warn-solid))}
.c-off,.c-pause{--metric-color:rgb(var(--st-neutral-solid))}
.c-emerg{--metric-color:rgb(var(--st-crit-solid))}
.c-notchecked{--metric-color:rgb(var(--text-secondary))}
#emerg-banner{display:none;width:100%;background:rgb(var(--st-crit-bg));border:1px solid rgb(var(--st-crit-bd));color:rgb(var(--st-crit-fg));padding:10px 20px;margin-bottom:16px;font-weight:700;animation:blink 1.5s infinite;cursor:pointer}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.5}}
#reconnect-banner{display:none;background:rgb(var(--st-warn-bg));border:1px solid rgb(var(--st-warn-bd));border-radius:var(--radius-md);color:rgb(var(--st-warn-fg));padding:10px 16px;margin-bottom:16px;font-weight:600}
.toolbar{padding:16px;display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;background:rgb(var(--surface-raised));border:1px solid rgb(var(--border-subtle));border-radius:var(--radius-md);margin-bottom:16px}
.toolbar label{display:flex;flex-direction:column;gap:4px;color:rgb(var(--text-secondary));font-size:12px;line-height:18px}
.toolbar label:has(input[type=checkbox]){flex-direction:row;align-items:center;align-self:center}
.toolbar select,.toolbar input,.form-input{background:rgb(var(--surface-raised));border:1px solid rgb(var(--border-default));color:rgb(var(--text-primary));min-height:32px;padding:5px 10px;border-radius:var(--radius-sm);font-size:12px;max-width:100%}
.toolbar input[type=checkbox]{min-height:auto;accent-color:rgb(var(--action-solid))}
.toolbar>span{align-self:center}
.btn-primary{background:rgb(var(--action-solid))!important;border-color:rgb(var(--action-solid))!important;color:rgb(var(--action-fg))!important}
.btn-primary:hover{background:rgb(var(--action-solid-hover))!important}
.credit-bar{min-height:28px;padding:4px 24px;line-height:20px;background:rgb(var(--surface-sunken));border-bottom:1px solid rgb(var(--border-subtle));color:rgb(var(--text-tertiary));font-size:11px;flex-shrink:0}
.sidebar{width:248px;flex-shrink:0;display:flex;flex-direction:column;background:rgb(var(--nav-surface));color:rgb(var(--nav-ink));border-right:1px solid rgb(var(--nav-border));z-index:30;transition:width var(--dur-base) var(--ease-out)}
.brand{height:56px;display:flex;align-items:center;gap:10px;padding:0 16px;border-bottom:1px solid rgb(var(--nav-border));flex-shrink:0;font-size:13px;font-weight:600;white-space:nowrap}
.brand-mark{width:28px;height:28px}
.nav-scroll{flex:1;overflow-y:auto;padding:12px 8px}
.nav-group+.nav-group{margin-top:20px}
.nav-label{padding:0 12px 6px;font-size:11px;line-height:16px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:rgb(var(--nav-muted))}
.tab{position:relative;display:flex;align-items:center;justify-content:flex-start;gap:12px;width:100%;height:34px;padding:0 12px;margin:2px 0;border:none;border-radius:var(--radius-md);background:transparent;color:rgb(var(--nav-muted));font-size:13px;font-weight:500;text-align:left;white-space:nowrap}
.tab svg{width:16px;height:16px;color:rgb(var(--nav-soft))}
.tab:hover,.sidebar-footer button:hover{background:rgb(var(--nav-hover));color:rgb(var(--nav-ink))}
.tab.active{color:rgb(var(--nav-ink));background:rgb(var(--nav-active));font-weight:600}
.tab.active:before{content:'';position:absolute;left:0;top:7px;bottom:7px;width:3px;border-radius:4px;background:rgb(var(--nav-rail))}
.tab.active svg{color:rgb(var(--nav-ink))}
.sidebar-footer{padding:8px;border-top:1px solid rgb(var(--nav-border))}
.sidebar-footer button{justify-content:flex-start;gap:12px;width:100%;height:36px;border:none;background:transparent;color:rgb(var(--nav-muted))}
.sidebar-footer p{padding:4px 12px;font-size:11px;color:rgb(var(--nav-muted))}
.sidebar-collapsed .sidebar{width:64px}
.sidebar-collapsed .nav-text,.sidebar-collapsed .nav-label,.sidebar-collapsed .sidebar-footer p{display:none}
.sidebar-collapsed .tab{justify-content:center;padding:0}
.sidebar-collapsed .brand{padding:0 18px}
.sidebar-collapsed #collapseIcon{transform:rotate(180deg)}
.sidebar-collapsed .sidebar-footer button{justify-content:center;padding:0}
.mobile-menu,.nav-backdrop{display:none}
.skip-link{position:fixed;top:8px;left:8px;transform:translateY(-200%);z-index:90;background:rgb(var(--action-solid));color:rgb(var(--action-fg));padding:8px 12px;border-radius:6px}
.skip-link:focus{transform:none}
.tab-content{display:none;min-width:0}.tab-content.active{display:block}
table{width:100%;border-collapse:collapse;background:rgb(var(--surface-raised));font-size:12px;line-height:18px}
.table-wrap{overflow:auto;width:100%;max-height:65vh;border:1px solid rgb(var(--border-subtle));border-radius:var(--radius-md);margin-bottom:20px}
thead th{background:rgb(var(--surface-sunken));padding:10px 12px;text-align:left;border-bottom:1px solid rgb(var(--border-subtle));font-size:11px;line-height:16px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:rgb(var(--text-tertiary));white-space:nowrap;position:sticky;top:0;z-index:1}
tbody tr{border-bottom:1px solid rgb(var(--border-subtle))}
tbody tr:hover{background:rgb(var(--surface-hover))}
tbody tr:last-child{border-bottom:0}
td{padding:10px 12px;font-size:12px;vertical-align:middle}
td b{font-weight:600}
td[colspan]{padding:32px!important;text-align:center}
.pill{display:inline-flex;align-items:center;padding:1px 7px;border-radius:var(--radius-xs);font-size:11px;line-height:18px;font-weight:500;white-space:nowrap}
.ON_SHIFT,.ACTIVE{background:rgb(var(--st-good-bg));color:rgb(var(--st-good-fg));border:1px solid rgb(var(--st-good-bd))}
.SICK_LEAVE,.SICK{background:rgb(var(--st-warn-bg));color:rgb(var(--st-warn-fg));border:1px solid rgb(var(--st-warn-bd))}
.OFF,.DONE{background:rgb(var(--st-neutral-bg));color:rgb(var(--st-neutral-fg));border:1px solid rgb(var(--st-neutral-bd))}
.EMERGENCY{background:rgb(var(--st-crit-bg));color:rgb(var(--st-crit-fg));border:1px solid rgb(var(--st-crit-bd));animation:blink 1.5s infinite}
.AUTO_LOGOUT{background:rgb(var(--st-crit-bg));color:rgb(var(--st-crit-fg));border:1px solid rgb(var(--st-crit-bd))}
.NOT_CHECKED_IN{background:rgb(var(--st-muted-bg));color:rgb(var(--st-muted-fg));border:1px solid rgb(var(--st-muted-bd))}
.PAUSE{background:rgb(var(--st-neutral-bg));color:rgb(var(--st-neutral-fg));border:1px solid rgb(var(--st-neutral-bd))}
tr.emergency-row{background:rgb(var(--st-crit-bg))}
tr.not-checked-row{background:rgb(var(--surface-sunken))}
tr.pause-row{background:rgb(var(--st-neutral-bg))}
.warn-icon{color:rgb(var(--st-warn-solid));font-size:.85rem}
.la-section{margin-top:24px}
.la-section-title{font-size:16px;line-height:24px;font-weight:600;color:rgb(var(--text-primary));margin-bottom:16px}
.la-kpi-row{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px}
.la-kpi{display:flex;flex-direction:column;align-items:flex-start;padding:16px 20px;border-radius:var(--radius-md);background:rgb(var(--surface-raised));border:1px solid rgb(var(--border-subtle));border-top:3px solid var(--metric-color);color:rgb(var(--text-secondary))}
.la-kpi>div:first-child{font:700 24px/32px var(--font-mono);color:var(--metric-color)}
.la-SELF{--metric-color:rgb(var(--st-good-solid))}
.la-MANUAL{--metric-color:rgb(var(--st-info-solid))}
.la-AUTO{--metric-color:rgb(var(--st-warn-solid))}
.la-OPEN{--metric-color:rgb(var(--st-crit-solid))}
.chip-SELF{background:rgb(var(--st-good-bg));color:rgb(var(--st-good-fg));border:1px solid rgb(var(--st-good-bd));display:inline-block;padding:1px 7px;border-radius:4px;font-size:.74rem;font-weight:600}
.chip-MANUAL{background:rgb(var(--st-info-bg));color:rgb(var(--st-info-fg));border:1px solid rgb(var(--st-info-bd));display:inline-block;padding:1px 7px;border-radius:4px;font-size:.74rem;font-weight:600}
.chip-AUTO{background:rgb(var(--st-warn-bg));color:rgb(var(--st-warn-fg));border:1px solid rgb(var(--st-warn-bd));display:inline-block;padding:1px 7px;border-radius:4px;font-size:.74rem;font-weight:600}
.chip-OPEN{background:rgb(var(--st-crit-bg));color:rgb(var(--st-crit-fg));border:1px solid rgb(var(--st-crit-bd));display:inline-block;padding:1px 7px;border-radius:4px;font-size:.74rem;font-weight:600}
.chip-INVALID{background:rgb(var(--st-crit-solid));color:rgb(var(--text-inverse));border:1px solid rgb(var(--st-crit-bd));display:inline-block;padding:1px 7px;border-radius:4px;font-size:.74rem;font-weight:600}
tr.la-open-row{background:rgb(var(--st-crit-bg))}
tr.la-invalid-row{background:rgb(var(--st-crit-bg));outline:1px solid rgb(var(--st-crit-bd))}
.action-btn{padding:3px 8px;border-radius:var(--radius-sm);min-height:28px;font-size:11px;line-height:18px;font-weight:500;margin:2px;white-space:nowrap}
.btn-checkin{background:rgb(var(--action-solid));color:rgb(var(--action-fg))}
.btn-logout{background:rgb(var(--action-solid));color:rgb(var(--action-fg))}
.btn-checkin:hover,.btn-logout:hover{background:rgb(var(--action-solid-hover));border-color:rgb(var(--action-solid-hover))}
.btn-ack{background:rgb(var(--st-crit-solid));color:rgb(var(--text-inverse));animation:blink 1s infinite}
.mute-btn,.icon-btn{background:transparent;border-color:transparent;padding:6px 8px;color:rgb(var(--text-secondary))}
.lang-btn{font-weight:400;min-width:32px;text-align:center}
.section-title{font-weight:600;color:rgb(var(--text-primary));font-size:16px;line-height:24px;margin:24px 0 12px}
.import-box{padding:20px;border:1px solid rgb(var(--border-subtle));border-radius:var(--radius-md);background:rgb(var(--surface-raised));margin-bottom:20px}
.import-box h3{font-size:16px;font-weight:600;margin-bottom:8px}
.import-box p{font-size:13px;color:rgb(var(--text-secondary))}
.import-box input[type=file]{display:block;margin:10px 0;max-width:100%;color:rgb(var(--text-primary));font-size:12px}
.import-box input::file-selector-button{font:inherit;padding:6px 12px;margin-right:10px;border:1px solid rgb(var(--border-default));border-radius:var(--radius-sm);background:rgb(var(--surface-sunken));color:rgb(var(--text-primary));cursor:pointer}
.result-box{margin-top:12px;padding:12px;background:rgb(var(--surface-raised));border-radius:6px;border:1px solid rgb(var(--border-default))}
.err-list{color:rgb(var(--st-crit-fg));margin-top:8px;font-size:.8rem}
.tl-badge{display:inline-block;color:rgb(var(--text-secondary));font-size:12px;white-space:nowrap}
.performed-by-input{background:rgb(var(--surface-page));border:1px solid rgb(var(--border-default));color:rgb(var(--text-primary));padding:4px 8px;border-radius:5px;font-size:.8rem;width:160px}
.wic-form-panel{padding:24px;background:rgb(var(--surface-overlay))}
.wic-form-panel label{font-size:.82rem;display:flex;flex-direction:column;gap:4px;color:rgb(var(--text-primary))}
.form-input{background:rgb(var(--surface-page));border:1px solid rgb(var(--border-default));color:rgb(var(--text-primary));padding:5px 10px;border-radius:6px;font-size:.85rem}
.wa-chip{display:inline-block;padding:2px 8px;border-radius:4px;margin:2px 3px 2px 0;font-size:.74rem;white-space:nowrap}
.wa-main{background:rgb(var(--st-good-bg));color:rgb(var(--st-good-fg));border:1px solid rgb(var(--st-good-bd))}
.wa-backup{background:rgb(var(--st-info-bg));color:rgb(var(--st-info-fg));border:1px solid rgb(var(--st-info-bd))}
.wa-regional{background:rgb(var(--st-learn-bg));color:rgb(var(--st-learn-fg));border:1px solid rgb(var(--st-learn-bd))}
.wa-present{background:rgb(var(--st-good-solid));color:rgb(var(--text-inverse));border:2px solid rgb(var(--st-good-bd));font-weight:700;font-size:.78rem;padding:3px 9px}
.wa-present:hover{background:rgb(var(--st-good-solid));border-color:rgb(var(--st-good-fg))}
.wa-present small{color:rgba(0,0,0,.55);font-weight:400}
body.light .wa-present{background:rgb(var(--st-good-fg));color:rgb(var(--text-inverse));border-color:rgb(var(--st-good-bd))}
body.light .wa-present small{color:rgba(255,255,255,.7)}
.wa-assigned{background:transparent;color:rgb(var(--text-secondary));border:1px solid rgb(var(--border-default))}
.wa-days{font-size:.78rem;color:rgb(var(--text-secondary));white-space:nowrap}
.btn-toggle.active{background:rgb(var(--action-solid))!important;border-color:rgb(var(--action-solid))!important;color:rgb(var(--action-fg))!important}
#waPopup{position:fixed;z-index:50;background:rgb(var(--surface-overlay));border:1px solid rgb(var(--border-default));border-radius:var(--radius-lg);padding:16px;min-width:220px;max-width:calc(100vw - 24px);max-height:calc(100dvh - 24px);overflow:auto;box-shadow:var(--shadow-lg);font-size:12px;display:none}
#waPopup .pop-name{font-weight:700;color:rgb(var(--text-primary));margin-bottom:6px;font-size:.9rem}
#waPopup .pop-row{display:flex;justify-content:space-between;gap:16px;padding:3px 0;border-bottom:1px solid rgb(var(--border-subtle))}
#waPopup .pop-row:last-child{border:none}
#waPopup .pop-label{color:rgb(var(--text-secondary))}
#waPopup .pop-val{color:rgb(var(--text-primary));font-weight:600}
#waPopup .pop-status{display:inline-block;padding:1px 8px;border-radius:8px;font-size:.74rem;font-weight:700;margin-bottom:6px}
.panel-info{padding:12px 16px!important;margin-bottom:16px;background:rgb(var(--surface-raised));border:1px solid rgb(var(--border-subtle));border-radius:var(--radius-md);font-size:12px!important;color:rgb(var(--text-secondary))}
.panel-info:empty{display:none}
.dialog{margin:auto;width:480px;max-width:calc(100vw - 32px);max-height:calc(100dvh - 32px);overflow:auto;padding:24px;background:rgb(var(--surface-overlay));color:rgb(var(--text-primary));border:1px solid rgb(var(--border-default));border-radius:var(--radius-lg);box-shadow:var(--shadow-xl)}
.dialog::backdrop{background:rgb(var(--surface-scrim) / .55)}
.dialog h2{font-size:18px;line-height:26px;font-weight:600;margin-bottom:8px}
.dialog-description{color:rgb(var(--text-secondary));font-size:13px;white-space:pre-line;margin-bottom:20px}
.dialog-actions{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:8px;margin-top:20px}
.dialog select{width:100%;min-height:36px}
.dialog-choice{padding:12px 16px;background:rgb(var(--surface-sunken));border:1px solid rgb(var(--border-subtle));border-radius:var(--radius-md);margin:16px 0}
.dialog-heading{display:flex;justify-content:space-between;gap:16px;align-items:center;margin-bottom:16px}
.wic-form-panel{width:720px}
.wic-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.wic-fields input{width:100%;min-width:0!important}
.wic-fields label{min-width:0}
.danger-action{background:rgb(var(--st-crit-bg));border-color:rgb(var(--st-crit-bd));color:rgb(var(--st-crit-fg))}
#err-toast{display:none;position:fixed;bottom:22px;right:22px;z-index:80;background:rgb(var(--surface-overlay));border:1px solid rgb(var(--st-crit-bd));border-radius:var(--radius-md);padding:12px 16px;max-width:min(420px,calc(100vw - 32px));box-shadow:var(--shadow-lg);align-items:flex-start;gap:10px}
#err-toast-msg{flex:1;font-size:13px;color:rgb(var(--st-crit-fg));word-break:break-word}
@media(min-width:901px) and (max-width:1250px){.counters{grid-template-columns:repeat(3,minmax(0,1fr))}.topbar .control-label{display:none}}
@media(max-width:1100px){#clock{display:none}.topbar{gap:8px}.topbar-title{font-size:14px}}
@media(max-width:900px){
  .sidebar,.sidebar-collapsed .sidebar{position:fixed;inset:0 auto 0 0;width:248px;z-index:60;transform:translateX(-100%);transition:transform var(--dur-base)}
  .nav-open .sidebar{transform:none}
  .nav-open .nav-backdrop{display:block;position:fixed;inset:0;background:rgb(var(--surface-scrim) / .55);border:none;border-radius:0;z-index:50}
  .sidebar-collapsed .nav-text,.sidebar-collapsed .nav-label,.sidebar-collapsed .sidebar-footer p{display:block}
  .sidebar-collapsed .tab,.sidebar-collapsed .sidebar-footer button{justify-content:flex-start;padding:0 12px}
  .sidebar-collapsed .brand{padding:0 16px}
  .mobile-menu{display:inline-flex}
  #collapseBtn{display:none}
  .topbar{padding:8px 12px;flex-wrap:wrap}
  .topbar .control-label,.topbar-divider{display:none}
  .header-right{gap:4px}
  .page-container{padding:20px 16px}
  .credit-bar{padding:4px 16px;font-size:10px}
  .counters{grid-template-columns:repeat(3,minmax(0,1fr))}
  .counter{padding:12px}
  .toolbar{gap:10px}
}
@media(max-width:540px){
  .topbar-title{max-width:calc(100vw - 90px);white-space:normal}
  .header-right{width:100%;justify-content:flex-end}
  .page-heading{align-items:flex-start}.page-heading h1{font-size:20px;line-height:28px}
  .page-heading>.connection-state{display:none}
  .counters,.la-kpi-row{grid-template-columns:repeat(2,minmax(0,1fr))}
  .toolbar label{width:100%}.toolbar label input:not([type=checkbox]),.toolbar label select{width:100%!important;min-width:0!important}
  .toolbar label:has(input[type=checkbox]){width:auto}
  .table-wrap{max-height:70vh}
  .wic-fields{grid-template-columns:1fr}
  #laTypeCtrl{max-width:100%;overflow:auto}
}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<a class="skip-link" href="#main-content" data-i18n="skip_content">Skip to content</a>
<div class="app-shell">
<button class="nav-backdrop" onclick="setMobileNav(false)" tabindex="-1" data-i18n-aria="nav_close"></button>
<aside class="sidebar" id="sidebar" data-i18n-aria="nav_main">
  <div class="brand">
    <svg class="brand-mark" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="7" fill="rgb(var(--brand-accent))"/><path d="M5 16h5.2l2.6-6.4 4.2 12.8 2.6-6.4H27" fill="none" stroke="rgb(var(--brand-eon-ink))" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
    <span class="nav-text">ShiftKiosk <span style="color:rgb(var(--nav-muted));font-weight:400">/ Pulse</span></span>
  </div>
  <nav class="nav-scroll" data-i18n-aria="nav_main">
    <div class="nav-group" id="navOperations"><p class="nav-label" data-i18n="nav_operations">Operations</p></div>
    <div class="nav-group" id="navWic"><p class="nav-label" data-i18n="nav_wic">WIC Management</p></div>
    <div class="nav-group" id="navAdmin"><p class="nav-label" data-i18n="nav_administration">Administration</p></div>
  </nav>
  <div class="sidebar-footer">
    <button id="collapseBtn" onclick="toggleSidebar()" aria-controls="sidebar" aria-expanded="true"><svg id="collapseIcon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m14 6-6 6 6 6"/></svg><span class="nav-text" data-i18n="nav_collapse">Collapse sidebar</span></button>
    <p>Infosys E.ON · GSD / WIC</p>
  </div>
</aside>
<div class="app-column">
<header class="topbar">
  <button class="mobile-menu icon-btn" id="menuBtn" onclick="setMobileNav(!document.body.classList.contains('nav-open'))" aria-controls="sidebar" aria-expanded="false" data-i18n-aria="nav_open"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M3 12h18M3 18h18"/></svg></button>
  <span class="topbar-title" id="topbarTitle" data-i18n="tab_live">Live</span>
  <div class="header-right">
    <time id="clock"></time>
    <span class="topbar-divider" aria-hidden="true"></span>
    <div class="seg-ctrl">
      <button class="seg-btn active" id="btnDE" onclick="setLang('de')">DE</button>
      <button class="seg-btn" id="btnEN" onclick="setLang('en')">EN</button>
    </div>
    <div class="seg-ctrl" id="themeCtrl">
      <button class="seg-btn" id="btnLight" onclick="setThemeMode('light')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg><span data-i18n="lbl_light">Light</span></button>
      <button class="seg-btn active" id="btnDark" onclick="setThemeMode('dark')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span data-i18n="lbl_dark">Dark</span></button>
    </div>
    <button class="mute-btn" id="muteBtn" onclick="toggleMute()" aria-pressed="false"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/></svg><span class="control-label" id="muteBtnText"></span></button>
    <button class="icon-btn" id="refreshBtn" onclick="refreshData()" data-i18n-aria="btn_refresh_hdr"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg><span class="control-label" data-i18n="btn_refresh_hdr"></span></button>
  </div>
</header>
<div class="credit-bar" data-i18n="credit_line"></div>
<main class="page-scroll" id="main-content" tabindex="-1">
<div class="page-container">
<button id="emerg-banner" onclick="switchTab('live')" aria-live="assertive"></button>
<div id="reconnect-banner" role="status"></div>
<div class="page-heading">
  <div><div class="eyebrow" id="pageGroup" data-i18n="nav_operations">Operations</div><h1 id="pageTitle" data-i18n="tab_live">Live</h1><p id="pageDescription" data-i18n="desc_live"></p></div>
  <span class="connection-state" id="connectionState" role="status"><span class="live-dot"></span><span id="connectionText" data-i18n="connection_connecting"></span></span>
</div>
<div class="counters">
  <button class="counter c-on" data-status="ACTIVE" onclick="filterByStatus('ACTIVE')"><span data-i18n="cnt_on_lbl">On Shift</span><span id="cnt-on">0</span></button>
  <button class="counter c-sick" data-status="SICK" onclick="filterByStatus('SICK')"><span data-i18n="cnt_sick_lbl">Sick</span><span id="cnt-sick">0</span></button>
  <button class="counter c-off" data-status="DONE" onclick="filterByStatus('DONE')"><span data-i18n="cnt_off_lbl">Off</span><span id="cnt-off">0</span></button>
  <button class="counter c-emerg" data-status="EMERGENCY" onclick="filterByStatus('EMERGENCY')"><span data-i18n="cnt_emerg_lbl">Emergency</span><span id="cnt-emerg">0</span></button>
  <button class="counter c-notchecked" data-status="NOT_CHECKED_IN" onclick="filterByStatus('NOT_CHECKED_IN')"><span data-i18n="cnt_notchecked_lbl">Not checked in</span><span id="cnt-notchecked">0</span></button>
  <button class="counter c-pause" data-status="PAUSE" onclick="filterByStatus('PAUSE')"><span data-i18n="cnt_pause_lbl">Pause</span><span id="cnt-pause">0</span></button>
</div>
<div class="tabs" id="navigationSource" hidden>
  <div class="tab active" id="tab-btn-live" onclick="switchTab('live')"><span class="live-dot"></span><span data-i18n="tab_live">Live</span></div>
  <div class="tab" id="tab-btn-summary" onclick="switchTab('summary')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg><span data-i18n="tab_summary">Shift Summary</span></div>
  <div class="tab" id="tab-btn-import" onclick="switchTab('import')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg><span data-i18n="tab_import">Import / Admin</span></div>
  <div class="tab" id="tab-btn-audit" onclick="switchTab('audit')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1" ry="1"/></svg><span data-i18n="tab_audit">Audit Log</span></div>
  <div class="tab" id="tab-btn-wic" onclick="switchTab('wic')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><path d="M3 21h18"/><path d="M5 21V7l8-4v18"/><path d="M19 21V11l-6-4"/></svg><span data-i18n="tab_wic">WIC Coverage</span></div>
  <div class="tab" id="tab-btn-wicagents" onclick="switchTab('wicagents')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg><span data-i18n="tab_wicagents">WIC Agents</span></div>
  <div class="tab" id="tab-btn-wicreport" onclick="switchTab('wicreport')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg><span data-i18n="tab_wicreport">WIC Attendance</span></div>
  <div class="tab" id="tab-btn-worked" onclick="switchTab('worked')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-right:4px;vertical-align:middle"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg><span data-i18n="tab_worked">Hours Report</span></div>
</div>

<!-- LIVE TAB -->
<div id="tab-live" class="tab-content active">
  <div class="group-tabs" id="groupTabs" style="display:flex;gap:6px;margin-bottom:12px;flex-wrap:wrap">
    <button class="counter group-tab active" data-group="" onclick="setGroupFilter('')"><span class="group-tab-label" data-i18n="grp_all">All</span><span class="group-count" data-count-group="">0</span></button>
    <button class="counter group-tab" data-group="WIC" onclick="setGroupFilter('WIC')"><span class="group-tab-label">WIC</span><span class="group-count" data-count-group="WIC">0</span></button>
    <button class="counter group-tab" data-group="VOICE" onclick="setGroupFilter('VOICE')"><span class="group-tab-label" data-i18n="grp_voice">Voice</span><span class="group-count" data-count-group="VOICE">0</span></button>
    <button class="counter group-tab" data-group="VWIC" onclick="setGroupFilter('VWIC')"><span class="group-tab-label">VWIC</span><span class="group-count" data-count-group="VWIC">0</span></button>
    <button class="counter group-tab" data-group="BO" onclick="setGroupFilter('BO')"><span class="group-tab-label">BO</span><span class="group-count" data-count-group="BO">0</span></button>
    <button class="counter group-tab" data-group="UNASSIGNED" onclick="setGroupFilter('UNASSIGNED')"><span class="group-tab-label" data-i18n="grp_unassigned">Unassigned</span><span class="group-count" data-count-group="UNASSIGNED">0</span></button>
  </div>
  <div class="toolbar">
    <label><span data-i18n="lbl_tl_filter">TL Filter</span>: <select id="tlFilter" onchange="applyTLFilter(this.value)">
      <option value="" data-i18n="opt_all_teams">All Teams</option>
    </select></label>
    <label><span data-i18n="lbl_status">Status</span>: <select id="statusFilter" onchange="applyStatusFilter(this.value)">
      <option value="" data-i18n="opt_all">All</option>
      <option value="NOT_CHECKED_IN" data-i18n="opt_not_checked">Not Checked In</option>
      <option value="ACTIVE" data-i18n="opt_active">Active</option>
      <option value="SICK" data-i18n="opt_sick">Sick</option>
      <option value="DONE" data-i18n="opt_off">Off</option>
      <option value="EMERGENCY" data-i18n="opt_emergency">Emergency</option>
      <option value="AUTO_LOGOUT" data-i18n="opt_auto_logout">Auto Logout</option>
      <option value="PAUSE" data-i18n="opt_pause">Pause</option>
    </select></label>
    <label><span data-i18n="lbl_agent">Agent</span>: <input type="text" id="agentFilter" oninput="applyAgentFilter(this.value)" data-i18n-ph="ph_search_name" placeholder="Name suchen" style="width:160px"></label>
    <label><span data-i18n="lbl_performed_by">Performed by</span>:
      <input class="performed-by-input" id="performedBy" data-i18n-ph="ph_your_name" placeholder="Ihr Name" value="">
    </label>
    <button onclick="exportAttendanceCSV()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span data-i18n="btn_export_csv">Export CSV</span></button>
    <button onclick="exportWorkedReport()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg><span data-i18n="btn_worked_report">Hours Report</span></button>
    <button onclick="showLive()" class="btn-primary"><span class="live-dot"></span><span data-i18n="btn_live">Live</span></button>
    <span id="last-update" style="color:rgb(var(--text-secondary));font-size:.78rem;margin-left:8px"></span>
  </div>
  <div class="table-wrap"><table>
    <thead id="liveHead"><tr>
      <th data-i18n="th_full_name">Full Name</th>
      <th data-i18n="th_tl">Team Leader</th>
      <th data-i18n="th_group">Group</th>
      <th data-i18n="th_status">Status</th>
      <th data-i18n="th_checkin">Check-in</th>
      <th data-i18n="th_on_shift">On Shift</th>
      <th data-i18n="th_checkout">Check-out</th>
      <th data-i18n="th_note">Note</th>
      <th data-i18n="th_actions">Actions</th>
    </tr></thead>
    <tbody id="liveBody"></tbody>
  </table></div>
</div>

<!-- SUMMARY TAB -->
<div id="tab-summary" class="tab-content">
  <div class="toolbar">
    <label><span data-i18n="lbl_date_from">From</span>: <input type="date" id="summaryFrom"></label>
    <label><span data-i18n="lbl_date_to">To</span>: <input type="date" id="summaryTo"></label>
    <button onclick="setThisWeek();loadSummary();" data-i18n="btn_this_week">This Week</button>
    <label><span data-i18n="lbl_tl_filter">TL Filter</span>: <select id="summaryTLFilter" onchange="loadSummary()">
      <option value="" data-i18n="opt_all_teams">All Teams</option>
    </select></label>
    <label><span data-i18n="lbl_group_filter">Group</span>: <select id="summaryGroupFilter" onchange="loadSummary()">
      <option value="" data-group-opt="" data-i18n="grp_all" data-glabel="All">All</option>
      <option value="WIC" data-group-opt="WIC" data-glabel="WIC">WIC</option>
      <option value="VOICE" data-group-opt="VOICE" data-i18n="grp_voice" data-glabel="Voice">Voice</option>
      <option value="VWIC" data-group-opt="VWIC" data-glabel="VWIC">VWIC</option>
      <option value="BO" data-group-opt="BO" data-glabel="BO">BO</option>
      <option value="UNASSIGNED" data-group-opt="UNASSIGNED" data-i18n="grp_unassigned" data-glabel="Unassigned">Unassigned</option>
    </select></label>
    <button onclick="loadSummary()" data-i18n="btn_filter">Filter</button>
    <button onclick="exportSummaryCSV()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span data-i18n="btn_export_csv">Export CSV</span></button>
  </div>
  <div class="table-wrap"><table><thead><tr>
    <th data-i18n="lbl_date">Date</th>
    <th data-i18n="th_full_name">Full Name</th>
    <th data-i18n="th_tl">Team Leader</th>
    <th data-i18n="th_group">Group</th>
    <th data-i18n="th_login">Login</th>
    <th data-i18n="th_logout">Logout</th>
    <th data-i18n="th_hours">Hours</th>
    <th data-i18n="th_remark">Remark</th>
  </tr></thead><tbody id="summaryBody"></tbody></table></div>
</div>

<!-- WORKED REPORT TAB -->
<div id="tab-worked" class="tab-content">
  <div class="toolbar">
    <label><span data-i18n="lbl_date_from">From</span>: <input type="date" id="workedFrom"></label>
    <label><span data-i18n="lbl_date_to">To</span>: <input type="date" id="workedTo"></label>
    <button onclick="setWorkedThisWeek();loadWorkedReport();loadLogoutAudit();" data-i18n="btn_this_week">This Week</button>
    <label><span data-i18n="lbl_tl_filter">TL Filter</span>: <select id="workedTLFilter" onchange="loadWorkedReport()">
      <option value="" data-i18n="opt_all_teams">All Teams</option>
    </select></label>
    <label><span data-i18n="lbl_group_filter">Group</span>: <select id="workedGroupFilter" onchange="loadWorkedReport()">
      <option value="" data-group-opt="" data-i18n="grp_all" data-glabel="All">All</option>
      <option value="WIC" data-group-opt="WIC" data-glabel="WIC">WIC</option>
      <option value="VOICE" data-group-opt="VOICE" data-i18n="grp_voice" data-glabel="Voice">Voice</option>
      <option value="VWIC" data-group-opt="VWIC" data-glabel="VWIC">VWIC</option>
      <option value="BO" data-group-opt="BO" data-glabel="BO">BO</option>
      <option value="UNASSIGNED" data-group-opt="UNASSIGNED" data-i18n="grp_unassigned" data-glabel="Unassigned">Unassigned</option>
    </select></label>
    <button onclick="loadWorkedReport();loadLogoutAudit();" data-i18n="btn_filter">Filter</button>
    <button onclick="exportWorkedCSV()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span data-i18n="btn_export_csv">Export CSV</span></button>
  </div>
  <div class="table-wrap"><table><thead><tr>
    <th data-i18n="th_full_name">Full Name</th>
    <th data-i18n="th_tl">Team Leader</th>
    <th data-i18n="th_group">Group</th>
    <th data-i18n="th_days_worked">Days Worked</th>
    <th data-i18n="th_total_hours">Total Hours</th>
    <th data-i18n="th_avg_hours">Avg h/Day</th>
    <th data-i18n="th_auto_logouts">Auto-Logouts</th>
  </tr></thead><tbody id="workedBody"></tbody></table></div>

  <!-- LOGOUT AUDIT SECTION -->
  <div class="la-section">
    <div class="la-section-title" data-i18n="la_title">Logout Audit</div>
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:10px;flex-wrap:wrap">
      <div class="seg-ctrl" id="laTypeCtrl">
        <button class="seg-btn active" data-type="all" onclick="setLaType('all')" data-i18n="la_all">All</button>
        <button class="seg-btn" data-type="SELF" onclick="setLaType('SELF')" data-i18n="la_self">Self</button>
        <button class="seg-btn" data-type="MANUAL" onclick="setLaType('MANUAL')" data-i18n="la_manual">Manual</button>
        <button class="seg-btn" data-type="AUTO" onclick="setLaType('AUTO')" data-i18n="la_auto">Automatic</button>
        <button class="seg-btn" data-type="OPEN" onclick="setLaType('OPEN')" data-i18n="la_open">Open</button>
      </div>
      <button onclick="exportLaCSV()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>CSV</button>
      <button onclick="exportLaXLSX()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>XLSX</button>
    </div>
    <div class="la-kpi-row" id="laKpiRow">
      <div class="la-kpi la-SELF" id="laKpiSelf" onclick="setLaType('SELF')"><div id="laKpiSelfN">0</div><div style="font-size:.74rem;font-weight:400" data-i18n="la_self">Self</div></div>
      <div class="la-kpi la-MANUAL" id="laKpiManual" onclick="setLaType('MANUAL')"><div id="laKpiManualN">0</div><div style="font-size:.74rem;font-weight:400" data-i18n="la_manual">Manual</div></div>
      <div class="la-kpi la-AUTO" id="laKpiAuto" onclick="setLaType('AUTO')"><div id="laKpiAutoN">0</div><div style="font-size:.74rem;font-weight:400" data-i18n="la_auto">Automatic</div></div>
      <div class="la-kpi la-OPEN" id="laKpiOpen" onclick="setLaType('OPEN')"><div id="laKpiOpenN">0</div><div style="font-size:.74rem;font-weight:400" data-i18n="la_open">Open</div></div>
    </div>
    <div class="table-wrap"><table><thead><tr>
      <th data-i18n="th_date">Date</th>
      <th data-i18n="th_full_name">Full Name</th>
      <th data-i18n="th_tl">Team Leader</th>
      <th>WIC</th>
      <th data-i18n="la_checkin">Check-in</th>
      <th data-i18n="la_checkout">Check-out</th>
      <th data-i18n="la_hours">Hours</th>
      <th data-i18n="la_logout_type">Logout Type</th>
      <th data-i18n="la_closed_by">Closed By</th>
    </tr></thead><tbody id="laBody"></tbody></table></div>
  </div>
</div>

<!-- IMPORT TAB -->
<div id="tab-import" class="tab-content">
  <form class="import-box" id="agentImportForm" onsubmit="importAgents(event)">
    <h3 data-i18n="import_title">Import agents</h3>
    <p data-i18n="import_description"></p>
    <label for="agentImportFile" data-i18n="import_file">Excel file (.xlsx)</label>
    <input type="file" id="agentImportFile" accept=".xlsx" required>
    <div class="dialog-actions">
      <button type="button" onclick="window.open('/api/agents-template','_blank')" data-i18n="import_template">Download template</button>
      <button type="submit" id="agentImportBtn" class="btn-primary" data-i18n="import_submit">Import</button>
    </div>
    <div id="importResult" class="result-box" role="status" hidden></div>
  </form>
  <div class="section-title" data-i18n="sec_agent_list">Agent List</div>
  <div class="toolbar">
    <label><span data-i18n="lbl_tl">TL</span>: <select id="agentTLFilter" onchange="loadAgentList()">
      <option value="" data-i18n="opt_all_simple">All</option>
    </select></label>
    <label><input type="checkbox" id="showInactive" onchange="loadAgentList()"> <span data-i18n="lbl_show_inactive">Show inactive</span></label>
    <button onclick="exportAgentsCSV()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span data-i18n="btn_export_csv">Export CSV</span></button>
  </div>
  <div class="table-wrap"><table><thead><tr>
    <th data-i18n="th_full_name">Full Name</th><th data-i18n="th_tl">Team Leader</th><th data-i18n="th_employee_id">Employee ID</th>
    <th data-i18n="th_windows_username">Windows Username</th><th data-i18n="th_location">Location</th>
    <th data-i18n="th_group">Group</th><th data-i18n="th_active_hdr">Active</th>
  </tr></thead><tbody id="agentListBody"></tbody></table></div>
  <div class="section-title" data-i18n="sec_wic_centers">WIC Centers</div>
  <div class="toolbar">
    <button onclick="showWicForm()" class="btn-primary" data-i18n="btn_add_wic">+ Add WIC Center</button>
  </div>
  <dialog id="wicForm" class="dialog wic-form-panel" aria-labelledby="wicFormTitle">
    <div class="dialog-heading"><h2 id="wicFormTitle" data-i18n="sec_wic_centers">WIC Centers</h2><button class="icon-btn" onclick="cancelWicForm()" data-i18n-aria="nav_close">&times;</button></div>
    <input type="hidden" id="wicEditId">
    <div class="wic-fields">
      <label><span data-i18n="lbl_wic_city">City *</span><input type="text" id="wicCity" class="form-input" data-i18n-ph="ph_wic_city" placeholder="Stadt" style="min-width:160px"></label>
      <label><span data-i18n="lbl_wic_loc_id">Location ID</span><input type="text" id="wicLocation" class="form-input" data-i18n-ph="ph_wic_loc_id" placeholder="z.B. DE~45131~Essen~…" style="min-width:240px"></label>
      <label><span data-i18n="lbl_wic_address">Address</span><input type="text" id="wicAddress" class="form-input" data-i18n-ph="ph_wic_street" placeholder="Straße" style="min-width:200px"></label>
    </div>
    <div class="wic-fields" style="margin-top:16px">
      <label><span data-i18n="lbl_mon">Mon</span><input type="text" id="wicMon" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label><span data-i18n="lbl_tue">Tue</span><input type="text" id="wicTue" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label><span data-i18n="lbl_wed">Wed</span><input type="text" id="wicWed" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label><span data-i18n="lbl_thu">Thu</span><input type="text" id="wicThu" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label><span data-i18n="lbl_fri">Fri</span><input type="text" id="wicFri" class="form-input" placeholder="08:00 - 13:00" style="min-width:140px"></label>
      <label><span data-i18n="lbl_sat">Sat</span><input type="text" id="wicSat" class="form-input" placeholder="Geschlossen" style="min-width:110px"></label>
      <label><span data-i18n="lbl_sun">Sun</span><input type="text" id="wicSun" class="form-input" placeholder="Geschlossen" style="min-width:110px"></label>
    </div>
    <div id="wicFormError" class="err-list" role="alert"></div>
    <div class="dialog-actions">
      <button onclick="cancelWicForm()" data-i18n="btn_cancel">Cancel</button>
      <button id="wicSaveBtn" onclick="saveWicCenter()" class="btn-primary" data-i18n="btn_save">Save</button>
    </div>
  </dialog>
  <div class="table-wrap"><table><thead><tr>
    <th data-i18n="th_wic_city">City</th><th data-i18n="th_wic_location">Location</th><th data-i18n="th_wic_address">Address</th>
    <th data-i18n="th_mon_fri">Mon–Fri</th><th data-i18n="th_wic_actions">Actions</th>
  </tr></thead><tbody id="wicCentersBody"></tbody></table></div>
</div>

<!-- AUDIT TAB -->
<div id="tab-audit" class="tab-content">
  <div class="toolbar">
    <button onclick="loadAuditLog()" data-i18n="btn_audit_refresh">↻ Refresh</button>
  </div>
  <div class="table-wrap"><table><thead><tr>
    <th data-i18n="th_time">Time</th><th data-i18n="th_agent">Agent</th><th data-i18n="th_action">Action</th><th data-i18n="th_performed_by">Performed by</th><th data-i18n="th_note">Note</th>
  </tr></thead><tbody id="auditBody"></tbody></table></div>
</div>

<!-- WIC AGENTEN TAB -->
<div id="tab-wicagents" class="tab-content">
  <div class="toolbar">
    <label><span data-i18n="lbl_search">Search</span>: <input type="text" id="wicAgentsFilter" oninput="filterWicAgents(this.value)" data-i18n-ph="ph_city_agent" placeholder="Stadt oder Agent" style="width:220px"></label>
    <button onclick="loadWicAgents()" class="btn-primary" data-i18n="btn_wicagents_refresh">↻ Refresh</button>
    <span id="wicAgentsInfo" style="color:rgb(var(--text-secondary));font-size:.78rem;margin-left:8px"></span>
  </div>
  <div class="table-wrap"><table>
    <thead><tr>
      <th data-i18n="th_wic_city">City</th>
      <th data-i18n="th_opening_days">Opening Days</th>
      <th style="color:rgb(var(--st-good-fg))">MAIN</th>
      <th style="color:rgb(var(--st-info-fg))">BACKUP</th>
      <th style="color:rgb(var(--st-learn-fg))">REGIONAL</th>
    </tr></thead>
    <tbody id="wicAgentsBody"></tbody>
  </table></div>
</div>

<!-- WIC ATTENDANCE REPORT TAB -->
<div id="tab-wicreport" class="tab-content">
  <div class="toolbar">
    <button onclick="setWicRptToday();loadWicReport()" data-i18n="btn_today">Today</button>
    <button onclick="setWicRptWeek();loadWicReport()" data-i18n="btn_this_week">This Week</button>
    <label><span data-i18n="lbl_date_from">From</span>: <input type="date" id="wicRptFrom"></label>
    <label><span data-i18n="lbl_date_to">To</span>: <input type="date" id="wicRptTo"></label>
    <label><span data-i18n="lbl_wic_center">WIC Center</span>:
      <select id="wicRptCenter" style="min-width:180px">
        <option value="" data-i18n="opt_all_wic">All WIC Centers</option>
      </select>
    </label>
    <button onclick="loadWicReport()" data-i18n="btn_filter">Filter</button>
    <button id="wicRptBtnAgent" class="btn-toggle active" onclick="setWicRptView('agent')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg><span data-i18n="btn_by_agent">By Agent</span></button>
    <button id="wicRptBtnCenter" class="btn-toggle" onclick="setWicRptView('center')"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M3 21h18"/><path d="M5 21V7l8-4v18"/><path d="M19 21V11l-6-4"/></svg><span data-i18n="btn_by_center">By Center</span></button>
    <button onclick="exportWicRptCSV()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span data-i18n="btn_export_csv">Export CSV</span></button>
    <button onclick="exportWicRptXLSX()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg><span data-i18n="btn_export_xlsx">XLSX</span></button>
  </div>
  <div id="wicRptInfo" style="color:rgb(var(--text-secondary));font-size:.78rem;padding:4px 0 8px 0"></div>
  <div class="table-wrap"><table>
    <thead><tr id="wicRptHead"></tr></thead>
    <tbody id="wicRptBody"></tbody>
  </table></div>
</div>

<!-- WIC COVERAGE TAB -->
<div id="tab-wic" class="tab-content">
  <div class="toolbar">
    <label><span data-i18n="lbl_wic_date">Date</span>: <input type="date" id="wicDate"></label>
    <label><span data-i18n="lbl_wic_center">WIC Center</span>:
      <select id="wicSelect" style="min-width:200px">
        <option value="" data-i18n="opt_select_wic">-- Select --</option>
      </select>
    </label>
    <button onclick="loadWicCoverage()" class="btn-primary"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg><span data-i18n="btn_load">Load</span></button>
    <button onclick="exportWicXlsx()"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:middle;margin-right:3px"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span data-i18n="btn_export_excel">Export Excel</span></button>
  </div>
  <div id="wicCoverageInfo" style="padding:8px 20px;font-size:.82rem;color:rgb(var(--text-secondary))"></div>
  <div class="table-wrap"><table><thead><tr>
    <th data-i18n="th_full_name">Full Name</th><th data-i18n="th_tl">Team Leader</th>
    <th data-i18n="th_checkin">Check-in</th><th data-i18n="th_checkout">Check-out</th>
    <th data-i18n="th_wic_open">WIC Open</th><th data-i18n="th_wic_close">WIC Close</th>
    <th data-i18n="th_covered">Covered</th>
  </tr></thead><tbody id="wicCoverageBody"></tbody></table></div>
</div>

</div>
</main>
</div>
</div>
<div id="waPopup" role="dialog" tabindex="-1" data-i18n-aria="chip_tooltip"></div>
<dialog id="confirmDialog" class="dialog" aria-labelledby="confirmTitle" aria-describedby="confirmMessage">
  <h2 id="confirmTitle"></h2>
  <p id="confirmMessage" class="dialog-description"></p>
  <form method="dialog" class="dialog-actions">
    <button value="cancel" autofocus data-i18n="btn_cancel">Cancel</button>
    <button id="confirmAccept" value="confirm" class="btn-primary"></button>
  </form>
</dialog>
<script>
const I18N={
de:{
  skip_content:'Zum Inhalt',nav_main:'Hauptnavigation',nav_operations:'Betrieb',nav_wic:'WIC Management',
  nav_administration:'Verwaltung',nav_collapse:'Einklappen',nav_expand:'Navigation erweitern',
  nav_open:'Navigation öffnen',nav_close:'Schließen',
  connection_connecting:'Verbindung wird aufgebaut',connection_live:'Live verbunden',connection_retry:'Verbindung getrennt',
  desc_live:'Live-Anwesenheit, Schichtstatus und manuelle Aktionen.',
  desc_summary:'Tägliche Schichten, An- und Abmeldungen im gewählten Zeitraum.',
  desc_import:'Agenten importieren und WIC-Standorte verwalten.',
  desc_audit:'Protokoll aller manuellen Supervisor-Aktionen.',
  desc_wic:'Anwesenheit und Abdeckung eines WIC-Standorts prüfen.',
  desc_wicagents:'MAIN-, BACKUP- und REGIONAL-Zuordnungen mit Anwesenheitsdetails.',
  desc_wicreport:'WIC-Anwesenheit nach Agent oder Standort auswerten.',
  desc_worked:'Arbeitsstunden und Abmeldearten im gewählten Zeitraum.',
  import_title:'Agenten importieren',import_description:'WIC-Schichtplan (.xlsx) hochladen, um Agenten anzulegen oder zu aktualisieren.',
  import_file:'Excel-Datei (.xlsx)',import_template:'Vorlage herunterladen',import_submit:'Importieren',
  import_confirm:'Agenten aus dieser Datei anlegen oder aktualisieren?',
  import_result:'Neu: {{inserted}} · Aktualisiert: {{updated}} · Übersprungen: {{skipped}}',
  import_invalid:'Bitte eine .xlsx-Datei auswählen.',import_busy:'Import läuft…',
  page_title:'Shift Kiosk Dashboard – Infosys E.ON',
  btn_mute:'Stumm',btn_unmute:'Ton an',
  btn_refresh_hdr:'Aktualisieren',
  lbl_light:'Hell',lbl_dark:'Dunkel',
  banner_emergency:'NOTFALL — zum Anzeigen klicken',
  banner_reconnect:'Verbindung getrennt — wird wiederhergestellt…',
  credit_line:'Entwickelt von Nebojsa Stojnic — mit der selbstlosen Unterst\xFCtzung von Ion Ciuceanu — gesponsert von Sankar.',
  cnt_on_lbl:'Im Dienst',cnt_sick_lbl:'Krank',cnt_off_lbl:'Abwesend',
  cnt_emerg_lbl:'Notfall',cnt_notchecked_lbl:'Nicht eingecheckt',cnt_pause_lbl:'Pause',
  tab_live:'Anwesenheit',tab_summary:'Schicht\xFCbersicht',
  tab_import:'Import / Admin',tab_audit:'Audit-Protokoll',
  tab_wic:'WIC-Abdeckung',tab_wicagents:'WIC-Agenten',
  lbl_tl_filter:'TL Filter',opt_all_teams:'Alle Teams',
  lbl_group_filter:'Gruppe',th_group:'Gruppe',grp_all:'Alle',grp_voice:'Voice',grp_unassigned:'Nicht zugeordnet',
  lbl_status:'Status',opt_all:'Alle',
  opt_not_checked:'Nicht eingecheckt',opt_active:'Aktiv',opt_sick:'Krank',
  opt_off:'Abwesend',opt_emergency:'Notfall',opt_auto_logout:'Auto-Abmeldung',opt_pause:'Pause',
  lbl_agent:'Agent',ph_search_name:'Name suchen',
  lbl_performed_by:'Durchgef\xFChrt von',ph_your_name:'Ihr Name',
  btn_export_csv:'Export CSV',
  btn_worked_report:'Arbeitsstunden-Bericht',btn_live:'Live',
  th_full_name:'Name',th_tl:'Team Leader',th_status:'Status',
  th_checkin:'Check-in',th_on_shift:'Im Dienst',
  th_checkout:'Check-out',th_note:'Notiz',th_actions:'Aktionen',
  lbl_date:'Datum',btn_filter:'Filtern',
  th_agent:'Agent',th_hostname:'Hostname',th_start:'Beginn',
  th_end:'Ende',th_duration:'Dauer',th_auto_logout_hdr:'Auto-Abmeldung',
  sec_agent_list:'Agentenliste',lbl_tl:'TL',opt_all_simple:'Alle',
  lbl_show_inactive:'Inaktive anzeigen',
  th_employee_id:'Mitarb.-Nr.',th_windows_username:'Benutzername',
  th_location:'Standort',th_active_hdr:'Aktiv',
  sec_wic_centers:'WIC-Zentren',btn_add_wic:'+ WIC-Zentrum hinzuf\xFCgen',
  lbl_wic_city:'Stadt *',lbl_wic_loc_id:'Standort-ID',lbl_wic_address:'Adresse',
  ph_wic_city:'Stadt',ph_wic_loc_id:'z.B. DE~45131~Essen~…',ph_wic_street:'Stra\xDFe',
  lbl_mon:'Mo',lbl_tue:'Di',lbl_wed:'Mi',lbl_thu:'Do',
  lbl_fri:'Fr',lbl_sat:'Sa',lbl_sun:'So',
  val_closed:'Geschlossen',
  btn_save:'Speichern',btn_cancel:'Abbrechen',
  th_wic_city:'Stadt',th_wic_location:'Standort',th_wic_address:'Adresse',
  th_mon_fri:'Mo–Fr',th_wic_actions:'Aktionen',
  btn_audit_refresh:'↻ Aktualisieren',
  th_time:'Zeit',th_action:'Aktion',th_performed_by:'Durchgef\xFChrt von',
  lbl_search:'Suche',ph_city_agent:'Stadt oder Agent',
  btn_wicagents_refresh:'↻ Aktualisieren',
  th_opening_days:'\xD6ffnungstage',
  lbl_wic_date:'Datum',lbl_wic_center:'WIC-Zentrum',
  opt_select_wic:'-- Ausw\xE4hlen --',
  btn_load:'Laden',btn_export_excel:'Excel exportieren',
  th_wic_open:'WIC \xD6ffnung',th_wic_close:'WIC Schlie\xDFung',th_covered:'Abgedeckt',
  s_not_checked:'Nicht eingecheckt',s_active:'Aktiv',s_done:'Abwesend',
  s_sick:'Krankmeldung',s_emergency:'Notfall',s_auto_logout:'Auto-Abmeldung',s_pause:'Pause',
  raw_on_shift:'Im Dienst',raw_off:'Abgemeldet',raw_auto_logout:'Auto-Abmeldung',
  raw_sick_leave:'Krank',raw_emergency:'Notfall',raw_none:'Nicht eingestempelt',
  btn_checkin:'Einchecken',btn_logoff:'Abmelden',
  btn_ack_emergency:'Best\xE4tigen & Abmelden',
  confirm_checkin:'Agent einchecken?\\nDurchgef\xFChrt von: ',
  confirm_logoff:'Agent abmelden?\\nDurchgef\xFChrt von: ',
  confirm_ack:'NOTFALL BEST\xC4TIGEN?\\nDurchgef\xFChrt von: ',
  agent_active:'Aktiv',agent_inactive:'Inaktiv',
  last_updated:'Aktualisiert: ',wic_centers_label:'WIC-Zentren',
  no_data:'Keine Daten',dur_active:'Aktiv',dur_normal:'Normal',
  info_closed:'Geschlossen',info_covered_label:'Abgedeckt',
  covered_yes:'Ja',covered_no:'Nein',
  err_wic_select_date:'Bitte Datum und WIC-Zentrum ausw\xE4hlen',
  err_city_required:'Stadt ist erforderlich',
  err_delete_wic:'WIC-Zentrum l\xF6schen?',
  err_coverage_load:'Fehler beim Laden',err_generic:'Fehler: ',
  err_performed_by_required:'Bitte geben Sie Ihren echten Namen unter "Durchgef\xFChrt von" ein (nicht leer, nicht "Supervisor").',
  btn_edit:'Bearbeiten',btn_delete:'L\xF6schen',
  chip_tooltip:'Details anzeigen',
  popup_lbl_tl:'TL',popup_lbl_checkin:'Eingestempelt',popup_lbl_checkout:'Ausgestempelt',
  wr_col_period:'Zeitraum',wr_col_worked:'Agenten gearbeitet',
  wr_col_agent:'Agent',wr_col_name:'Name',wr_col_tl:'Teamleiter',
  wr_col_today:'Heute',wr_col_last7:'Letzte 7 Tage',wr_col_last14:'Letzte 14 Tage',
  lbl_date_from:'Von',lbl_date_to:'Bis',btn_this_week:'Diese Woche',
  th_login:'Anmeldung',th_logout:'Abmeldung',th_hours:'Stunden',
  th_remark:'Anmerkung',remark_ongoing:'laufend',
  tab_worked:'Stundenbericht',
  th_days_worked:'Arbeitstage',th_total_hours:'Gesamtstunden',
  th_avg_hours:'\xD8 Std/Tag',th_auto_logouts:'Auto-Abmeldungen',
  la_title:'Abmelde-Pr\xFCfung',la_all:'Alle',la_self:'Selbst',la_manual:'Manuell',
  la_auto:'Automatisch',la_open:'Offen',la_checkin:'Anmeldung',la_checkout:'Abmeldung',
  la_hours:'Stunden',la_logout_type:'Abmeldeart',la_closed_by:'Geschlossen von',
  la_system:'System',la_never:'Nie abgemeldet',la_over_threshold:'\xDCber Grenzwert',
  th_date:'Datum',
  loc_modal_title:'Standort ausw\xE4hlen',
  loc_modal_question:'Von wo arbeitet der Agent heute?',
  loc_preselect_confirm:'Einchecken best\xE4tigen',
  loc_home_office:'Virtueller WIC-Support',loc_cancel:'Abbrechen',
  loc_select_center:'WIC-Zentrum ausw\xE4hlen',
  wa_at_center:'Hier',wa_elsewhere:'Anderes WIC',wa_home_office_loc:'Virtueller WIC-Support',
  wa_not_checked_loc:'Nicht eingecheckt',wa_pause_lbl:'Pause',
  popup_lbl_pause:'Pause',popup_lbl_location:'Standort',
  tab_wicreport:'WIC-Anwesenheit',
  btn_today:'Heute',btn_by_agent:'Nach Agent',btn_by_center:'Nach Zentrum',
  btn_export_xlsx:'XLSX',opt_all_wic:'Alle WIC-Zentren',
  th_wic_center_col:'WIC-Zentrum',th_arrival:'Ankunft',th_departure:'Abgang',
  th_worked_hours:'Arbeitsstunden',th_pause:'Pause',
  wicr_ongoing:'laufend',wicr_rows:'{{n}} Eintr\xE4ge',
  wicr_no_data:'Keine WIC-Eintr\xE4ge f\xFCr diesen Zeitraum',
},
en:{
  skip_content:'Skip to content',nav_main:'Main navigation',nav_operations:'Operations',nav_wic:'WIC Management',
  nav_administration:'Administration',nav_collapse:'Collapse sidebar',nav_expand:'Expand sidebar',
  nav_open:'Open navigation',nav_close:'Close',
  connection_connecting:'Connecting',connection_live:'Live connected',connection_retry:'Disconnected',
  desc_live:'Live attendance, shift status and supervisor actions.',
  desc_summary:'Daily shifts, check-ins and check-outs for the selected period.',
  desc_import:'Import agents and manage WIC locations.',
  desc_audit:'A record of all manual supervisor actions.',
  desc_wic:'Review attendance and coverage at a WIC location.',
  desc_wicagents:'MAIN, BACKUP and REGIONAL assignments with attendance details.',
  desc_wicreport:'Review WIC attendance by agent or location.',
  desc_worked:'Worked hours and logout types for the selected period.',
  import_title:'Import agents',import_description:'Upload a WIC shift plan (.xlsx) to create or update agent records.',
  import_file:'Excel file (.xlsx)',import_template:'Download template',import_submit:'Import',
  import_confirm:'Create or update agents from this file?',
  import_result:'Inserted: {{inserted}} · Updated: {{updated}} · Skipped: {{skipped}}',
  import_invalid:'Please select an .xlsx file.',import_busy:'Importing…',
  page_title:'Shift Kiosk Dashboard – Infosys E.ON',
  btn_mute:'Mute',btn_unmute:'Unmute',
  btn_refresh_hdr:'Refresh',
  lbl_light:'Light',lbl_dark:'Dark',
  banner_emergency:'EMERGENCY — click to view',
  banner_reconnect:'Connection lost — reconnecting…',
  credit_line:'Developed by Nebojsa Stojnic — with the selfless support of Ion Ciuceanu — sponsored by Sankar.',
  cnt_on_lbl:'On Shift',cnt_sick_lbl:'Sick',cnt_off_lbl:'Off',
  cnt_emerg_lbl:'Emergency',cnt_notchecked_lbl:'Not checked in',cnt_pause_lbl:'Pause',
  tab_live:'Live',tab_summary:'Shift Summary',
  tab_import:'Import / Admin',tab_audit:'Audit Log',
  tab_wic:'WIC Coverage',tab_wicagents:'WIC Agents',
  lbl_tl_filter:'TL Filter',opt_all_teams:'All Teams',
  lbl_group_filter:'Group',th_group:'Group',grp_all:'All',grp_voice:'Voice',grp_unassigned:'Unassigned',
  lbl_status:'Status',opt_all:'All',
  opt_not_checked:'Not Checked In',opt_active:'Active',opt_sick:'Sick',
  opt_off:'Off',opt_emergency:'Emergency',opt_auto_logout:'Auto Logout',opt_pause:'Pause',
  lbl_agent:'Agent',ph_search_name:'Search name',
  lbl_performed_by:'Performed by',ph_your_name:'Your name',
  btn_export_csv:'Export CSV',
  btn_worked_report:'Hours Report',btn_live:'Live',
  th_full_name:'Full Name',th_tl:'Team Leader',th_status:'Status',
  th_checkin:'Check-in',th_on_shift:'On Shift',
  th_checkout:'Check-out',th_note:'Note',th_actions:'Actions',
  lbl_date:'Date',btn_filter:'Filter',
  th_agent:'Agent',th_hostname:'Hostname',th_start:'Start',
  th_end:'End',th_duration:'Duration',th_auto_logout_hdr:'Auto Logout',
  sec_agent_list:'Agent List',lbl_tl:'TL',opt_all_simple:'All',
  lbl_show_inactive:'Show inactive',
  th_employee_id:'Employee ID',th_windows_username:'Windows Username',
  th_location:'Location',th_active_hdr:'Active',
  sec_wic_centers:'WIC Centers',btn_add_wic:'+ Add WIC Center',
  lbl_wic_city:'City *',lbl_wic_loc_id:'Location ID',lbl_wic_address:'Address',
  ph_wic_city:'City',ph_wic_loc_id:'e.g. DE~45131~Essen~…',ph_wic_street:'Street',
  lbl_mon:'Mon',lbl_tue:'Tue',lbl_wed:'Wed',lbl_thu:'Thu',
  lbl_fri:'Fri',lbl_sat:'Sat',lbl_sun:'Sun',
  val_closed:'Closed',
  btn_save:'Save',btn_cancel:'Cancel',
  th_wic_city:'City',th_wic_location:'Location',th_wic_address:'Address',
  th_mon_fri:'Mon–Fri',th_wic_actions:'Actions',
  btn_audit_refresh:'↻ Refresh',
  th_time:'Time',th_action:'Action',th_performed_by:'Performed by',
  lbl_search:'Search',ph_city_agent:'City or agent',
  btn_wicagents_refresh:'↻ Refresh',
  th_opening_days:'Opening Days',
  lbl_wic_date:'Date',lbl_wic_center:'WIC Center',
  opt_select_wic:'-- Select --',
  btn_load:'Load',btn_export_excel:'Export Excel',
  th_wic_open:'WIC Open',th_wic_close:'WIC Close',th_covered:'Covered',
  s_not_checked:'Not Checked In',s_active:'Active',s_done:'Off',
  s_sick:'Sick Leave',s_emergency:'Emergency',s_auto_logout:'Auto Logout',s_pause:'Pause',
  raw_on_shift:'On Shift',raw_off:'Checked Out',raw_auto_logout:'Auto Logout',
  raw_sick_leave:'Sick',raw_emergency:'Emergency',raw_none:'Not checked in',
  btn_checkin:'Check In',btn_logoff:'Log Off',
  btn_ack_emergency:'Acknowledge & Log Off',
  confirm_checkin:'Check in this agent?\\nPerformed by: ',
  confirm_logoff:'Log off this agent?\\nPerformed by: ',
  confirm_ack:'ACKNOWLEDGE EMERGENCY?\\nPerformed by: ',
  agent_active:'Active',agent_inactive:'Inactive',
  last_updated:'Updated: ',wic_centers_label:'WIC centers',
  no_data:'No data',dur_active:'Active',dur_normal:'Normal',
  info_closed:'Closed',info_covered_label:'Covered',
  covered_yes:'Yes',covered_no:'No',
  err_wic_select_date:'Please select date and WIC center',
  err_city_required:'City is required',
  err_delete_wic:'Delete this WIC center?',
  err_coverage_load:'Error loading coverage',err_generic:'Error: ',
  err_performed_by_required:'Please enter your real name under "Performed by" (not empty, not "Supervisor").',
  btn_edit:'Edit',btn_delete:'Delete',
  chip_tooltip:'Show details',
  popup_lbl_tl:'TL',popup_lbl_checkin:'Check-in',popup_lbl_checkout:'Check-out',
  wr_col_period:'Period',wr_col_worked:'Agents worked',
  wr_col_agent:'Agent',wr_col_name:'Full Name',wr_col_tl:'Team Leader',
  wr_col_today:'Today',wr_col_last7:'Last 7 Days',wr_col_last14:'Last 14 Days',
  lbl_date_from:'From',lbl_date_to:'To',btn_this_week:'This Week',
  th_login:'Login',th_logout:'Logout',th_hours:'Hours',
  th_remark:'Remark',remark_ongoing:'ongoing',
  tab_worked:'Hours Report',
  th_days_worked:'Days Worked',th_total_hours:'Total Hours',
  th_avg_hours:'Avg h/Day',th_auto_logouts:'Auto-Logouts',
  la_title:'Logout Audit',la_all:'All',la_self:'Self',la_manual:'Manual',
  la_auto:'Automatic',la_open:'Open',la_checkin:'Check-in',la_checkout:'Check-out',
  la_hours:'Hours',la_logout_type:'Logout Type',la_closed_by:'Closed By',
  la_system:'System',la_never:'Never logged out',la_over_threshold:'Over Threshold',
  th_date:'Date',
  loc_modal_title:'Select Location',
  loc_modal_question:'Where is the agent working today?',
  loc_preselect_confirm:'Confirm Check-in',
  loc_home_office:'Virtual WIC Support',loc_cancel:'Cancel',  // stored value: HOME_OFFICE
  loc_select_center:'Select WIC Center',
  wa_at_center:'Here',wa_elsewhere:'Other WIC',wa_home_office_loc:'Virtual WIC Support',
  wa_not_checked_loc:'Not checked in',wa_pause_lbl:'Pause',
  popup_lbl_pause:'Pause',popup_lbl_location:'Location',
  tab_wicreport:'WIC Attendance',
  btn_today:'Today',btn_by_agent:'By Agent',btn_by_center:'By Center',
  btn_export_xlsx:'XLSX',opt_all_wic:'All WIC Centers',
  th_wic_center_col:'WIC Center',th_arrival:'Arrival',th_departure:'Departure',
  th_worked_hours:'Hours Worked',th_pause:'Pause',
  wicr_ongoing:'ongoing',wicr_rows:'{{n}} entries',
  wicr_no_data:'No WIC entries for this period',
}};
let LANG=localStorage.getItem('dash_lang')||'de';
const TAB_GROUPS={live:'nav_operations',summary:'nav_operations',worked:'nav_operations',wic:'nav_wic',wicagents:'nav_wic',wicreport:'nav_wic',import:'nav_administration',audit:'nav_administration'};
let currentTab='live';
const mobileNav=window.matchMedia('(max-width:900px)');
function initShell(){
  // Reuse the existing controls and IDs; navigation order is independent of loaders.
  document.querySelectorAll('.tab,.la-kpi').forEach(el=>{
    const button=document.createElement('button');
    for(const attr of el.attributes)button.setAttribute(attr.name,attr.value);
    button.append(...el.childNodes);
    el.replaceWith(button);
  });
  const groups={navOperations:['live','summary','worked'],navWic:['wic','wicagents','wicreport'],navAdmin:['import','audit']};
  Object.entries(groups).forEach(([id,tabs])=>tabs.forEach(name=>{
    const button=document.getElementById('tab-btn-'+name);
    button.querySelector('[data-i18n]').classList.add('nav-text');
    button.setAttribute('aria-controls','tab-'+name);
    document.getElementById(id).appendChild(button);
    document.getElementById('tab-'+name).setAttribute('aria-labelledby',button.id);
  }));
  document.getElementById('navigationSource').remove();
  document.getElementById('tab-live').prepend(document.querySelector('.counters'));
  document.querySelectorAll('.toolbar label').forEach(label=>{
    for(const node of label.childNodes){
      if(node.nodeType===Node.TEXT_NODE&&node.textContent.trim()===':')node.textContent='';
    }
  });
  ['wicRptInfo','wicCoverageInfo'].forEach(id=>document.getElementById(id).classList.add('panel-info'));
  document.querySelectorAll('.table-wrap').forEach(el=>{
    el.tabIndex=0;
    el.setAttribute('role','region');
  });
  document.body.classList.toggle('sidebar-collapsed',localStorage.getItem('kiosk_sidebar_collapsed')==='true');
  updateSidebar();
  mobileNav.addEventListener('change',()=>setMobileNav(false));
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'){
      if(document.body.classList.contains('nav-open'))setMobileNav(false);
      closeWaPopup();
    }
  });
  document.getElementById('main-content').addEventListener('scroll',closeWaPopup);
  window.addEventListener('resize',closeWaPopup);
  updatePageHeading();
}
function updateSidebar(){
  const collapsed=document.body.classList.contains('sidebar-collapsed');
  const button=document.getElementById('collapseBtn');
  button.setAttribute('aria-expanded',String(!collapsed));
  button.setAttribute('aria-label',t(collapsed?'nav_expand':'nav_collapse'));
  button.title=button.getAttribute('aria-label');
  document.getElementById('sidebar').inert=mobileNav.matches&&!document.body.classList.contains('nav-open');
}
function toggleSidebar(){
  document.body.classList.toggle('sidebar-collapsed');
  localStorage.setItem('kiosk_sidebar_collapsed',String(document.body.classList.contains('sidebar-collapsed')));
  updateSidebar();
}
function setMobileNav(open){
  document.body.classList.toggle('nav-open',open);
  document.getElementById('menuBtn').setAttribute('aria-expanded',String(open));
  document.querySelector('.app-column').inert=open;
  updateSidebar();
  if(open)document.getElementById('tab-btn-'+currentTab).focus();
  else if(mobileNav.matches)document.getElementById('menuBtn').focus();
}
function updatePageHeading(){
  [['topbarTitle','tab_'+currentTab],['pageTitle','tab_'+currentTab],['pageDescription','desc_'+currentTab],['pageGroup',TAB_GROUPS[currentTab]]].forEach(([id,key])=>{
    const el=document.getElementById(id);el.dataset.i18n=key;el.textContent=t(key);
  });
  document.querySelectorAll('.tab').forEach(button=>{
    const active=button.id==='tab-btn-'+currentTab;
    button.classList.toggle('active',active);
    if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
    button.setAttribute('aria-label',button.textContent.trim());
    button.title=button.textContent.trim();
  });
  document.querySelectorAll('.table-wrap').forEach(el=>{
    const panel=el.closest('.tab-content');
    el.setAttribute('aria-label',t('tab_'+panel.id.replace('tab-','')));
  });
}
function setConnectionState(connected){
  const el=document.getElementById('connectionText');
  el.dataset.i18n=connected?'connection_live':'connection_retry';
  el.textContent=t(el.dataset.i18n);
  document.getElementById('connectionState').classList.toggle('reconnecting',!connected);
}
function confirmAction(title,message,accept,danger=false){
  const dialog=document.getElementById('confirmDialog');
  document.getElementById('confirmTitle').textContent=title;
  document.getElementById('confirmMessage').textContent=message;
  const button=document.getElementById('confirmAccept');
  button.textContent=accept;
  button.className=danger?'danger-action':'btn-primary';
  dialog.returnValue='';
  return new Promise(resolve=>{
    dialog.addEventListener('close',()=>resolve(dialog.returnValue==='confirm'),{once:true});
    dialog.showModal();
  });
}
function t(key){return(I18N[LANG]||I18N.de)[key]||'['+key+']';}
function locale(){return LANG==='de'?'de-DE':'en-GB';}
function rawStatusKey(code){return{ON_SHIFT:'raw_on_shift',OFF:'raw_off',AUTO_LOGOUT:'raw_auto_logout',SICK_LEAVE:'raw_sick_leave',EMERGENCY:'raw_emergency'}[code]||'raw_none';}
function attStatusKey(code){return{NOT_CHECKED_IN:'s_not_checked',ACTIVE:'s_active',DONE:'s_done',SICK:'s_sick',EMERGENCY:'s_emergency',AUTO_LOGOUT:'s_auto_logout',PAUSE:'s_pause'}[code]||'s_not_checked';}
function setLang(lang){
  LANG=lang;localStorage.setItem('dash_lang',lang);
  document.getElementById('btnDE').classList.toggle('active',lang==='de');
  document.getElementById('btnEN').classList.toggle('active',lang==='en');
  applyI18n();
}

let muted=false, liveMode=true, ws, audioCtx;
let allAgents=[], currentTLFilter='', currentStatusFilter='', currentAgentFilter='', currentGroupFilter='';
let SESSION_TOKEN = '';
let HEADERS = {'Content-Type':'application/json','X-API-Key':''};
function showError(msg){
  const el=document.getElementById('err-toast');
  if(!el)return;
  document.getElementById('err-toast-msg').textContent=msg;
  el.style.display='flex';
  clearTimeout(el._t);
  el._t=setTimeout(()=>el.style.display='none',8000);
}
function emptyTable(body,columns){
  const row=document.createElement('tr'),cell=document.createElement('td');
  cell.colSpan=columns;cell.textContent=t('no_data');
  row.appendChild(cell);body.appendChild(row);
}

function updateMuteButton(){
  const button=document.getElementById('muteBtn');
  const label=muted?t('btn_unmute'):t('btn_mute');
  document.getElementById('muteBtnText').textContent=label;
  button.setAttribute('aria-label',label);button.title=label;
  button.setAttribute('aria-pressed',String(muted));
}
function toggleMute(){muted=!muted;updateMuteButton();}
function playAlert(){if(muted)return;try{if(!audioCtx)audioCtx=new(window.AudioContext||window.webkitAudioContext)();const o=audioCtx.createOscillator(),g=audioCtx.createGain();o.connect(g);g.connect(audioCtx.destination);o.frequency.value=880;g.gain.setValueAtTime(.4,audioCtx.currentTime);g.gain.exponentialRampToValueAtTime(.001,audioCtx.currentTime+1.2);o.start();o.stop(audioCtx.currentTime+1.2);}catch(e){}}
function fmtDate(ds){if(!ds)return'--';const d=new Date(ds+'T00:00:00');return String(d.getDate()).padStart(2,'0')+'.'+String(d.getMonth()+1).padStart(2,'0')+'.'+d.getFullYear();}
function fmtDateTime(ds){if(!ds)return'--';const d=new Date(String(ds).replace(' ','T'));return String(d.getDate()).padStart(2,'0')+'.'+String(d.getMonth()+1).padStart(2,'0')+'.'+d.getFullYear()+' '+String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0');}
function updateClock(){const n=new Date();document.getElementById('clock').textContent=String(n.getDate()).padStart(2,'0')+'.'+String(n.getMonth()+1).padStart(2,'0')+'.'+n.getFullYear()+' '+String(n.getHours()).padStart(2,'0')+':'+String(n.getMinutes()).padStart(2,'0');}
setInterval(updateClock,1000);updateClock();

function switchTab(name){
  if(!Object.hasOwn(TAB_GROUPS,name)){showError(t('err_generic')+'Unknown dashboard tab: '+name);return;}
  currentTab=name;
  Object.keys(TAB_GROUPS).forEach(t=>{
    document.getElementById('tab-'+t).classList.toggle('active',t===name);
  });
  updatePageHeading();
  closeWaPopup();
  if(document.body.classList.contains('nav-open'))setMobileNav(false);
  document.getElementById('main-content').scrollTop=0;
  if(name==='summary')loadSummary();
  if(name==='worked'){loadWorkedReport();loadLogoutAudit();}
  if(name==='import'){loadAgentList();loadTeamDropdowns();loadWicCenters();}
  if(name==='audit')loadAuditLog();
  if(name==='wic')loadWicCenters();
  if(name==='wicagents')loadWicAgents();
  if(name==='wicreport'){populateWicRptCenterDropdown();loadWicReport();}
}


function elapsedHHMM(isoStr){
  if(!isoStr)return'';
  const d=Date.now()-new Date(isoStr).getTime();
  if(d<0)return'';
  return Math.floor(d/3600000)+'h '+Math.floor((d%3600000)/60000)+'m';
}

function filterByStatus(s){
  document.getElementById('statusFilter').value=s;
  currentStatusFilter=s;
  if(currentTab!=='live')switchTab('live');
  renderLive(allAgents);
}

function applyTLFilter(v){currentTLFilter=v;renderLive(allAgents);updateCounters(allAgents);}
function applyStatusFilter(v){currentStatusFilter=v;renderLive(allAgents);}
function applyAgentFilter(v){currentAgentFilter=v;renderLive(allAgents);}
function setGroupFilter(v){
  currentGroupFilter=v;
  document.querySelectorAll('#groupTabs .group-tab').forEach(b=>{
    b.classList.toggle('active',b.dataset.group===v);
  });
  renderLive(allAgents);
  updateCounters(allAgents);
}
function groupScoped(agents){
  let scoped=agents;
  if(currentGroupFilter==='UNASSIGNED')scoped=scoped.filter(a=>!a.agent_group);
  else if(currentGroupFilter)scoped=scoped.filter(a=>a.agent_group===currentGroupFilter);
  if(currentTLFilter)scoped=scoped.filter(a=>a.team_leader===currentTLFilter);
  return scoped;
}
function groupLabel(g){
  if(!g)return t('grp_unassigned')||'Unassigned';
  if(g==='VOICE')return t('grp_voice')||'Voice';
  return g;
}
function setThemeMode(mode){
  const isLight=mode==='light';
  document.body.classList.toggle('light',isLight);
  document.getElementById('btnLight').classList.toggle('active',isLight);
  document.getElementById('btnDark').classList.toggle('active',!isLight);
  document.getElementById('btnLight').setAttribute('aria-pressed',String(isLight));
  document.getElementById('btnDark').setAttribute('aria-pressed',String(!isLight));
  localStorage.setItem('kiosk_theme',mode);
}

function renderLive(agents){
  allAgents=agents;
  let filtered=groupScoped(agents);
  if(currentStatusFilter)filtered=filtered.filter(a=>a.attendance_status===currentStatusFilter);
  if(currentAgentFilter)filtered=filtered.filter(a=>(a.full_name||'').toLowerCase().includes(currentAgentFilter.toLowerCase()));

  const body=document.getElementById('liveBody');
  body.innerHTML='';
  const hasEmerg=agents.some(a=>a.attendance_status==='EMERGENCY'&&!a.emergency_acked);
  document.querySelectorAll('.counter:not(.group-tab)').forEach(button=>{
    const selected=button.dataset.status===currentStatusFilter;
    button.classList.toggle('active',selected);
    button.setAttribute('aria-pressed',String(selected));
  });
  filtered.forEach(a=>{
    const emerg=a.attendance_status==='EMERGENCY'&&!a.emergency_acked;
    const tr=document.createElement('tr');
    if(emerg)tr.className='emergency-row';
    else if(a.attendance_status==='PAUSE')tr.className='pause-row';
    else if(a.attendance_status==='NOT_CHECKED_IN')tr.className='not-checked-row';

    const checkin=a.checkin_time?new Date(a.checkin_time).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'--';
    const checkout=a.checkout_time?new Date(a.checkout_time).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'}):
      (a.attendance_status==='ACTIVE'?'<em style="color:rgb(var(--text-secondary))">'+t('s_active')+'</em>':'--');

    let onShift='--';
    if(a.attendance_status==='ACTIVE'&&a.checkin_time){
      const mins=(Date.now()-new Date(a.checkin_time).getTime())/60000;
      onShift=elapsedHHMM(a.checkin_time)+(mins>480?' <span class="warn-icon">&#9888; 8h+</span>':'');
    }else if(a.attendance_status==='DONE'&&a.minutes_on_shift!=null){
      onShift=Math.floor(a.minutes_on_shift/60)+'h '+(a.minutes_on_shift%60)+'m';
    }

    // Action buttons
    let actions='';
    if(a.attendance_status==='NOT_CHECKED_IN'){
      actions=`<button class="action-btn btn-checkin" onclick="manualCheckin(${a.agent_id})">${t('btn_checkin')}</button>`;
    }else if(a.attendance_status==='ACTIVE'||a.attendance_status==='SICK'){
      actions=`<button class="action-btn btn-logout" onclick="manualLogout(${a.agent_id})">${t('btn_logoff')}</button>`;
    }else if(emerg){
      actions=`<button class="action-btn btn-ack" onclick="ackEmergency(${a.status_log_id})">${t('btn_ack_emergency')}</button>`;
    }

    const locBadge=a.work_location==='WIC'
      ?'<span class="pill" style="background:rgb(var(--st-wic-bg));color:rgb(var(--st-wic-fg));border:1px solid rgb(var(--st-wic-bd));margin-left:5px">WIC</span>'
      :a.work_location==='HOME_OFFICE'
        ?'<span class="pill" style="background:rgb(var(--st-info-bg));color:rgb(var(--st-info-fg));border:1px solid rgb(var(--st-info-bd));margin-left:5px">'+t('loc_home_office')+'</span>'
        :'';
    tr.innerHTML=
      '<td><b>'+a.full_name+'</b></td>'+
      '<td><span class="tl-badge">'+a.team_leader+'</span></td>'+
      '<td>'+groupLabel(a.agent_group)+'</td>'+
      '<td><span class="pill '+(a.attendance_status||'')+'">'+t(attStatusKey(a.attendance_status||'NOT_CHECKED_IN'))+'</span>'+((['ACTIVE','PAUSE'].includes(a.attendance_status))?locBadge:'')+'</td>'+
      '<td>'+checkin+'</td>'+
      '<td>'+onShift+'</td>'+
      '<td>'+checkout+'</td>'+
      '<td style="color:rgb(var(--text-secondary));max-width:180px;overflow:hidden;text-overflow:ellipsis">'+((a.attendance_status==='EMERGENCY'||a.attendance_status==='SICK')?a.status_note||'':'')+'</td>'+
      '<td>'+actions+'</td>';
    body.appendChild(tr);
  });

  if(!filtered.length)body.innerHTML='<tr><td colspan="9">'+t('no_data')+'</td></tr>';
  document.getElementById('emerg-banner').style.display=hasEmerg?'block':'none';
  if(hasEmerg)playAlert();
  document.getElementById('last-update').textContent=t('last_updated')+new Date().toLocaleTimeString(locale());
}

function groupCounts(agents){
  // Size of each group tab. The Team-Leader filter applies (so the numbers agree with
  // the table), the group tab itself and the status/name filters do not -- every tab
  // always reports its own group.
  let scoped=agents||[];
  if(currentTLFilter)scoped=scoped.filter(a=>a.team_leader===currentTLFilter);
  const c={TOTAL:scoped.length};
  scoped.forEach(a=>{const g=a.agent_group||'UNASSIGNED';c[g]=(c[g]||0)+1;});
  return c;
}
function renderGroupCounts(agents){
  const gc=groupCounts(agents||allAgents);
  document.querySelectorAll('#groupTabs .group-count').forEach(el=>{
    const g=el.dataset.countGroup||'';
    el.textContent=(g==='')?gc.TOTAL:(gc[g]||0);
  });
  document.querySelectorAll('option[data-group-opt]').forEach(o=>{
    const g=o.dataset.groupOpt||'';
    const n=(g==='')?gc.TOTAL:(gc[g]||0);
    const base=o.dataset.i18n?t(o.dataset.i18n):(o.dataset.glabel||o.textContent);
    o.textContent=base+' ('+n+')';
  });
}
function updateCounters(agents){
  const scoped=groupScoped(agents);
  const cnt={};
  scoped.forEach(a=>{cnt[a.attendance_status]=(cnt[a.attendance_status]||0)+1;});
  document.getElementById('cnt-on').textContent=cnt['ACTIVE']||0;
  document.getElementById('cnt-sick').textContent=cnt['SICK']||0;
  document.getElementById('cnt-off').textContent=cnt['DONE']||0;
  document.getElementById('cnt-emerg').textContent=cnt['EMERGENCY']||0;
  document.getElementById('cnt-notchecked').textContent=cnt['NOT_CHECKED_IN']||0;
  document.getElementById('cnt-pause').textContent=cnt['PAUSE']||0;
  renderGroupCounts(agents);
}

async function ensureToken(){
  if(!SESSION_TOKEN){
    try{const sr=await fetch('/api/session');const sd=await sr.json();SESSION_TOKEN=sd.token;HEADERS['X-API-Key']=SESSION_TOKEN;}
    catch(e){console.error('Token refresh failed:',e);}
  }
}
async function showLocationModal(agentId){
  const r=await fetch('/api/agent-location-options?agent_id='+agentId,{headers:{'X-API-Key':SESSION_TOKEN}});
  if(!r.ok){showError(t('err_generic')+'location options');return null;}
  const opts=await r.json();
  const centers=opts.wic_centers||[];
  if(centers.length===0)return{work_location:'HOME_OFFICE',wic_center_id:null};
  return new Promise((resolve)=>{
    const dlg=document.createElement('dialog');
    dlg.className='dialog';dlg.id='locationDialog';
    dlg.setAttribute('aria-labelledby','locationTitle');
    dlg.setAttribute('aria-describedby','locationQuestion');
    let result=null;
    function dismiss(value){result=value;dlg.close();}
    dlg.addEventListener('close',()=>{dlg.remove();resolve(result);},{once:true});
    dlg.innerHTML=`<h2 id="locationTitle">${t('loc_modal_title')}</h2><p id="locationQuestion" class="dialog-description">${t('loc_modal_question')}</p>`;
    if(centers.length===1){
      const c=centers[0];
      const roleCls={MAIN:'wa-main',BACKUP:'wa-backup',REGIONAL:'wa-regional'}[c.role]||'wa-main';
      const choice=document.createElement('div');choice.className='dialog-choice';
      const name=document.createElement('strong');name.textContent=c.name;
      const role=document.createElement('span');role.className='wa-chip '+roleCls;role.textContent=c.role;
      choice.append(name,' ',role);dlg.appendChild(choice);
      dlg.insertAdjacentHTML('beforeend',`<div class="dialog-actions"><button id="lmCancel" autofocus>${t('loc_cancel')}</button><button id="lmHO">${t('loc_home_office')}</button><button id="lmConfirm" class="btn-primary">${t('loc_preselect_confirm')}</button></div>`);
      dlg.querySelector('#lmConfirm').onclick=()=>dismiss({work_location:'WIC',wic_center_id:c.id});
      dlg.querySelector('#lmHO').onclick=()=>dismiss({work_location:'HOME_OFFICE',wic_center_id:null});
      dlg.querySelector('#lmCancel').onclick=()=>dismiss(null);
    }else{
      const select=document.createElement('select');select.id='lmSelect';select.className='form-input';
      select.setAttribute('aria-label',t('loc_select_center'));
      centers.forEach(c=>select.add(new Option(c.name+' ('+c.role+')','wic:'+c.id)));
      select.add(new Option(t('loc_home_office'),'ho'));dlg.appendChild(select);
      dlg.insertAdjacentHTML('beforeend',`<div class="dialog-actions"><button id="lmCancel" autofocus>${t('loc_cancel')}</button><button id="lmConfirm" class="btn-primary">${t('loc_preselect_confirm')}</button></div>`);
      dlg.querySelector('#lmConfirm').onclick=()=>{
        const v=dlg.querySelector('#lmSelect').value;
        dismiss(v==='ho'?{work_location:'HOME_OFFICE',wic_center_id:null}:{work_location:'WIC',wic_center_id:parseInt(v.split(':')[1])});
      };
      dlg.querySelector('#lmCancel').onclick=()=>dismiss(null);
    }
    document.body.appendChild(dlg);dlg.showModal();
  });
}
async function manualCheckin(agentId){
  await ensureToken();
  const loc=await showLocationModal(agentId);
  if(loc===null)return;
  const pb=document.getElementById('performedBy').value.trim();
  // GRC fix (2026-09-15): a real name is required; the input no longer defaults to "Supervisor".
  if(!pb||pb.toLowerCase()==='supervisor'){showError(t('err_performed_by_required'));return;}
  if(!await confirmAction(t('btn_checkin'),t('confirm_checkin')+pb,t('loc_preselect_confirm')))return;
  const r=await fetch('/api/manual-checkin',{method:'POST',headers:HEADERS,body:JSON.stringify({agent_id:agentId,performed_by:pb,work_location:loc.work_location,wic_center_id:loc.wic_center_id})});
  if(!r.ok)showError(t('err_generic')+await r.text());
  else{setTimeout(refreshData,500);}
}

async function manualLogout(agentId){
  const pb=document.getElementById('performedBy').value.trim();
  if(!pb||pb.toLowerCase()==='supervisor'){showError(t('err_performed_by_required'));return;}
  if(!await confirmAction(t('btn_logoff'),t('confirm_logoff')+pb,t('btn_logoff')))return;
  await ensureToken();
  const r=await fetch('/api/manual-logout',{method:'POST',headers:HEADERS,body:JSON.stringify({agent_id:agentId,performed_by:pb})});
  if(!r.ok)showError(t('err_generic')+await r.text());
  else{setTimeout(refreshData,500);}
}

async function ackEmergency(statusLogId){
  const pb=document.getElementById('performedBy').value.trim();
  if(!pb||pb.toLowerCase()==='supervisor'){showError(t('err_performed_by_required'));return;}
  if(!await confirmAction(t('s_emergency'),t('confirm_ack')+pb,t('btn_ack_emergency'),true))return;
  await ensureToken();
  const r=await fetch('/api/emergency/ack/'+statusLogId,{method:'POST',headers:HEADERS,body:JSON.stringify({acked_by:pb})});
  if(!r.ok)showError(t('err_generic')+await r.text());
}

function renderSummary(rows){
  const body=document.getElementById('summaryBody');body.innerHTML='';
  if(!rows||!rows.length){
    body.innerHTML='<tr><td colspan="8" style="text-align:center;color:rgb(var(--text-secondary));padding:20px">'+t('no_data')+'</td></tr>';
    return;
  }
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    if(r.is_ongoing) tr.style.background='rgb(var(--st-good-bg))';
    else if(r.was_auto_logout) tr.style.background='rgb(var(--st-crit-bg))';
    const dur=r.duration_minutes!=null
      ?Math.floor(r.duration_minutes/60)+'h '+(r.duration_minutes%60)+'m'
      :'--';
    const login=r.shift_start
      ?new Date(r.shift_start).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'})
      :'--';
    const logout=r.shift_end
      ?new Date(r.shift_end).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'})
      :(r.is_ongoing?'<span class="pill ON_SHIFT">'+t('remark_ongoing')+'</span>':'--');
    const remark=r.is_ongoing
      ?'<span class="pill ON_SHIFT">'+t('remark_ongoing')+'</span>'
      :(r.was_auto_logout
        ?'<span class="pill AUTO_LOGOUT">'+t('s_auto_logout')+'</span>'
        :'<span class="pill DONE">'+t('dur_normal')+'</span>');
    const dateStr=fmtDate(r.work_date);
    tr.innerHTML=
      '<td>'+dateStr+'</td>'+
      '<td><b>'+(r.full_name||r.agent_username)+'</b></td>'+
      '<td><span class="tl-badge">'+(r.team_leader||'')+'</span></td>'+
      '<td>'+groupLabel(r.agent_group)+'</td>'+
      '<td>'+login+'</td>'+
      '<td>'+logout+'</td>'+
      '<td>'+dur+'</td>'+
      '<td>'+remark+'</td>';
    body.appendChild(tr);
  });
}

function setThisWeek(){
  const today=new Date();
  const day=today.getDay(); // 0=Sun,1=Mon..6=Sat
  const daysToMon=day===0?6:day-1; // ISO: Monday is first day
  const mon=new Date(today);
  mon.setDate(today.getDate()-daysToMon);
  document.getElementById('summaryFrom').value=mon.toISOString().split('T')[0];
  document.getElementById('summaryTo').value=today.toISOString().split('T')[0];
}

async function loadSummary(){
  const from=document.getElementById('summaryFrom').value;
  const to=document.getElementById('summaryTo').value;
  const tl=document.getElementById('summaryTLFilter').value;
  const grp=document.getElementById('summaryGroupFilter').value;
  let q='';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  if(tl)q+='tl='+encodeURIComponent(tl)+'&';
  if(grp)q+='group='+encodeURIComponent(grp)+'&';
  const r=await fetch('/api/summary?'+q,{headers:{'X-API-Key':SESSION_TOKEN}});
  renderSummary(await r.json());
}

async function loadAgentList(){
  const tl=document.getElementById('agentTLFilter').value;
  const inactive=document.getElementById('showInactive').checked;
  let url='/api/agents?';
  if(tl)url+='tl='+encodeURIComponent(tl)+'&';
  if(inactive)url+='active=false';
  const r=await fetch(url,{headers:{'X-API-Key':SESSION_TOKEN}});
  const agents=await r.json();
  const body=document.getElementById('agentListBody');body.innerHTML='';
  if(!agents.length)emptyTable(body,7);
  agents.forEach(a=>{
    const tr=document.createElement('tr');
    // These two columns are stripped for unauthenticated callers once
    // anon_identifiers is enforced; they return in full under a supervisor
    // session. Render a dash rather than the literal "undefined".
    const _f=v=>(v===undefined||v===null||v==='')?'—':v;
    const _groups=['WIC','VOICE','VWIC','BO'];
    const _groupSel=document.createElement('select');
    _groupSel.className='form-input';_groupSel.style.cssText='padding:2px 4px;font-size:.85rem';
    _groupSel.add(new Option(t('grp_unassigned')||'Unassigned',''));
    _groups.forEach(g=>_groupSel.add(new Option(g,g)));
    _groupSel.value=a.agent_group||'';
    _groupSel.onchange=()=>updateAgentGroup(a.id,_groupSel.value,_groupSel);
    tr.innerHTML='<td>'+a.full_name+'</td><td>'+a.team_leader+'</td><td>'+_f(a.employee_id)+'</td>'+
      '<td>'+_f(a.windows_username)+'</td><td>'+a.location+'</td>'+
      '<td></td>'+
      '<td>'+(a.active?'<span style="color:rgb(var(--st-good-fg))">'+t('agent_active')+'</span>':'<span style="color:rgb(var(--text-secondary))">'+t('agent_inactive')+'</span>')+'</td>';
    tr.children[5].appendChild(_groupSel);
    body.appendChild(tr);
  });
}

async function updateAgentGroup(agentId,value,selectEl){
  selectEl.disabled=true;
  try{
    const r=await fetch('/api/agents/'+agentId+'/group',{method:'PATCH',
      headers:{'Content-Type':'application/json','X-API-Key':SESSION_TOKEN},
      body:JSON.stringify({agent_group:value||null})});
    if(!r.ok)throw new Error('save failed');
  }catch(e){showError(t('err_generic')+'group');console.error(e);}
  finally{selectEl.disabled=false;}
}

async function importAgents(event){
  event.preventDefault();
  const file=document.getElementById('agentImportFile').files[0];
  if(!file||!file.name.endsWith('.xlsx')){showError(t('import_invalid'));return;}
  if(!await confirmAction(t('import_title'),t('import_confirm')+'\\n'+file.name,t('import_submit')))return;
  const button=document.getElementById('agentImportBtn');
  const result=document.getElementById('importResult');
  button.disabled=true;button.textContent=t('import_busy');result.hidden=true;
  try{
    await ensureToken();
    const data=new FormData();data.append('file',file);
    const response=await fetch('/api/import-agents',{method:'POST',headers:{'X-API-Key':SESSION_TOKEN},body:data});
    if(!response.ok)throw new Error(await response.text());
    const summary=await response.json();
    result.textContent=t('import_result').replace('{{inserted}}',summary.inserted).replace('{{updated}}',summary.updated).replace('{{skipped}}',summary.skipped);
    if(summary.errors?.length){
      const errors=document.createElement('div');errors.className='err-list';
      errors.textContent=summary.errors.join('; ');result.appendChild(errors);
    }
    result.hidden=false;
    await loadAgentList();await loadTeamDropdowns();refreshData();
  }catch(error){showError(t('err_generic')+error.message);}
  finally{button.disabled=false;button.textContent=t('import_submit');}
}

async function loadTeamDropdowns(){
  const r=await fetch('/api/teams',{headers:{'X-API-Key':SESSION_TOKEN}});
  const teams=await r.json();
  ['tlFilter','agentTLFilter','summaryTLFilter','workedTLFilter'].forEach(id=>{
    const sel=document.getElementById(id);
    const selected=sel.value;
    while(sel.options.length>1)sel.remove(1);
    teams.forEach(t=>{const o=document.createElement('option');o.value=t;o.text=t;sel.appendChild(o);});
    sel.value=selected;
  });
}

async function loadAuditLog(){
  const r=await fetch('/api/audit-log',{headers:{'X-API-Key':SESSION_TOKEN}});
  const rows=await r.json();
  const body=document.getElementById('auditBody');body.innerHTML='';
  if(!rows.length)emptyTable(body,5);
  rows.forEach(row=>{
    const tr=document.createElement('tr');
    tr.innerHTML='<td>'+(row.performed_at?fmtDateTime(row.performed_at):'')+'</td>'+
      '<td>'+row.agent_full_name+'</td><td>'+row.action+'</td><td>'+row.performed_by+'</td><td>'+row.note+'</td>';
    body.appendChild(tr);
  });
}

function exportAttendanceCSV(){
  let q=currentTLFilter?'tl='+encodeURIComponent(currentTLFilter):'';
  if(currentGroupFilter){if(q)q+='&';q+='group='+encodeURIComponent(currentGroupFilter);}
  if(q)q+='&';
  window.open('/api/export/attendance/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportSummaryCSV(){
  const from=document.getElementById('summaryFrom').value;
  const to=document.getElementById('summaryTo').value;
  const tl=document.getElementById('summaryTLFilter').value;
  const grp=document.getElementById('summaryGroupFilter').value;
  let q='lang='+LANG+'&';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  if(tl)q+='tl='+encodeURIComponent(tl)+'&';
  if(grp)q+='group='+encodeURIComponent(grp)+'&';
  window.open('/api/export/summary/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportAgentsCSV(){
  const tl=document.getElementById('agentTLFilter').value;
  const inactive=document.getElementById('showInactive').checked;
  let q=tl?'tl='+encodeURIComponent(tl)+'&':'';
  if(inactive)q+='active=false&';
  window.open('/api/agents/export/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportWorkedReport(){switchTab('worked');}

function setWorkedThisWeek(){
  const today=new Date();
  const day=today.getDay();
  const daysToMon=day===0?6:day-1;
  const mon=new Date(today);
  mon.setDate(today.getDate()-daysToMon);
  document.getElementById('workedFrom').value=mon.toISOString().split('T')[0];
  document.getElementById('workedTo').value=today.toISOString().split('T')[0];
}
function renderWorkedReport(rows){
  const body=document.getElementById('workedBody');body.innerHTML='';
  if(!rows||!rows.length){
    body.innerHTML='<tr><td colspan="7" style="text-align:center;color:rgb(var(--text-secondary));padding:20px">'+t('no_data')+'</td></tr>';
    return;
  }
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    tr.innerHTML=
      '<td><b>'+(r.full_name||r.agent_username)+'</b></td>'+
      '<td><span class="tl-badge">'+(r.team_leader||'')+'</span></td>'+
      '<td>'+groupLabel(r.agent_group)+'</td>'+
      '<td>'+r.days_worked+'</td>'+
      '<td>'+(r.total_hours!=null?r.total_hours.toFixed(2):'--')+'</td>'+
      '<td>'+(r.avg_hours_day!=null?r.avg_hours_day.toFixed(2):'--')+'</td>'+
      '<td>'+(r.auto_logouts||0)+'</td>';
    body.appendChild(tr);
  });
}
async function loadWorkedReport(){
  const from=document.getElementById('workedFrom').value;
  const to=document.getElementById('workedTo').value;
  const tl=document.getElementById('workedTLFilter').value;
  const grp=document.getElementById('workedGroupFilter').value;
  let q='';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  if(tl)q+='tl='+encodeURIComponent(tl)+'&';
  if(grp)q+='group='+encodeURIComponent(grp)+'&';
  const r=await fetch('/api/worked-report?'+q,{headers:{'X-API-Key':SESSION_TOKEN}});
  renderWorkedReport(await r.json());
}
function exportWorkedCSV(){
  const from=document.getElementById('workedFrom').value;
  const to=document.getElementById('workedTo').value;
  const tl=document.getElementById('workedTLFilter').value;
  const grp=document.getElementById('workedGroupFilter').value;
  let q='lang='+LANG+'&';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  if(tl)q+='tl='+encodeURIComponent(tl)+'&';
  if(grp)q+='group='+encodeURIComponent(grp)+'&';
  window.open('/api/worked-report/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}

// ---- LOGOUT AUDIT ----
let laData=[], laCurrentType='all';
function _laTypeLabel(k){return{SELF:t('la_self'),MANUAL:t('la_manual'),AUTO:t('la_auto'),OPEN:t('la_open')}[k]||k;}
function _laFmtDT(s){if(!s)return'—';try{return new Date(String(s).replace(' ','T')).toLocaleString(locale(),{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'});}catch(e){return String(s).slice(0,16)||'—';}}
function _laFmtMin(m){if(m==null||m===undefined)return'—';const h=Math.floor(m/60),mn=m%60;return(h?h+'h ':'')+mn+'m';}
async function loadLogoutAudit(){
  const from=document.getElementById('workedFrom').value;
  const to=document.getElementById('workedTo').value;
  let q='type=all&';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  const r=await fetch('/api/logout-audit?'+q,{headers:{'X-API-Key':SESSION_TOKEN}});
  laData=await r.json();
  laCurrentType='all';
  document.querySelectorAll('#laTypeCtrl .seg-btn').forEach(b=>b.classList.toggle('active',b.dataset.type==='all'));
  document.querySelectorAll('.la-kpi').forEach(k=>k.classList.remove('active'));
  _laUpdateKpi(); renderLaTable(laData);
}
function setLaType(type){
  laCurrentType=type;
  document.querySelectorAll('#laTypeCtrl .seg-btn').forEach(b=>b.classList.toggle('active',b.dataset.type===type));
  const kpiIds={SELF:'laKpiSelf',MANUAL:'laKpiManual',AUTO:'laKpiAuto',OPEN:'laKpiOpen'};
  document.querySelectorAll('.la-kpi').forEach(k=>k.classList.remove('active'));
  if(kpiIds[type]) document.getElementById(kpiIds[type]).classList.add('active');
  const filtered=type==='all'?laData:laData.filter(r=>r.logout_type===type);
  renderLaTable(filtered);
}
function _laUpdateKpi(){
  const cnt=t=>laData.filter(r=>r.logout_type===t).length;
  document.getElementById('laKpiSelfN').textContent=cnt('SELF');
  document.getElementById('laKpiManualN').textContent=cnt('MANUAL');
  document.getElementById('laKpiAutoN').textContent=cnt('AUTO');
  document.getElementById('laKpiOpenN').textContent=cnt('OPEN');
}
function renderLaTable(rows){
  const body=document.getElementById('laBody'); body.innerHTML='';
  if(!rows||!rows.length){
    body.innerHTML='<tr><td colspan="9" style="text-align:center;color:rgb(var(--text-secondary));padding:20px">'+t('no_data')+'</td></tr>';
    return;
  }
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    if(r.is_invalid) tr.classList.add('la-invalid-row');
    else if(r.logout_type==='OPEN') tr.classList.add('la-open-row');
    const chip=r.is_invalid
      ?'<span class="chip-INVALID">INVALID</span>'
      :(r.logout_type?'<span class="chip-'+r.logout_type+'">'+_laTypeLabel(r.logout_type)+'</span>':'');
    const cb=r.closed_by?r.closed_by:'—';
    const dt=r.date?r.date.replace(/-/g,'.').slice(5)+'.'+r.date.slice(0,4):'';
    tr.innerHTML='<td>'+dt+'</td>'+
      '<td><b>'+(r.full_name||'')+'</b></td>'+
      '<td><span class="tl-badge">'+(r.team_leader||'')+'</span></td>'+
      '<td>'+(r.wic_center||'')+'</td>'+
      '<td>'+_laFmtDT(r.check_in)+'</td>'+
      '<td>'+(r.check_out?_laFmtDT(r.check_out):'<em style="color:rgb(var(--st-crit-fg))">'+t('la_never')+'</em>')+'</td>'+
      '<td>'+_laFmtMin(r.minutes_worked)+(r.over_threshold?'<span class="warn-icon" title="'+t('la_over_threshold')+'"> &#9679;</span>':'')+'</td>'+
      '<td>'+chip+'</td>'+
      '<td>'+cb+'</td>';
    body.appendChild(tr);
  });
}
function exportLaCSV(){
  const from=document.getElementById('workedFrom').value;
  const to=document.getElementById('workedTo').value;
  let q='lang='+LANG+'&type='+laCurrentType+'&';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  window.open('/api/logout-audit/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportLaXLSX(){
  const from=document.getElementById('workedFrom').value;
  const to=document.getElementById('workedTo').value;
  let q='lang='+LANG+'&type='+laCurrentType+'&';
  if(from)q+='date_from='+from+'&';
  if(to)q+='date_to='+to+'&';
  window.open('/api/logout-audit/xlsx?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}

function showLive(){liveMode=true;renderLive(allAgents);}

function refreshData(){
  fetch('/api/attendance',{headers:{'X-API-Key':SESSION_TOKEN}}).then(r=>r.json()).then(d=>{
    if(Array.isArray(d)){renderLive(d);updateCounters(d);}
  }).catch(e=>console.error('Refresh error:',e));
}
setInterval(()=>{if(liveMode)refreshData();},60000);

function connectWS(){
  const proto=location.protocol==='https:'?'wss':'ws';
  ws=new WebSocket(proto+'://'+location.host+'/ws');
  ws.onopen=()=>{document.getElementById('reconnect-banner').style.display='none';setConnectionState(true);};
  ws.onmessage=(e)=>{
    const msg=JSON.parse(e.data);
    if(msg.type==='ping')return;
    if(msg.agents){renderLive(msg.agents);updateCounters(msg.agents);}
    if(msg.teams){
      ['tlFilter','agentTLFilter','summaryTLFilter','workedTLFilter'].forEach(id=>{
        const sel=document.getElementById(id);
        const selected=sel.value;
        while(sel.options.length>1)sel.remove(1);
        msg.teams.forEach(t=>{const o=document.createElement('option');o.value=t;o.text=t;sel.appendChild(o);});
        sel.value=selected;
      });
    }
  };
  ws.onclose=()=>{document.getElementById('reconnect-banner').style.display='block';setConnectionState(false);setTimeout(connectWS,3000);};
  ws.onerror=()=>ws.close();
}

// WIC Agenten popup
let waPopupTrigger=null;
function closeWaPopup(){
  const pop=document.getElementById('waPopup');
  if(pop.style.display==='none'||!pop.style.display)return;
  const hadFocus=pop.contains(document.activeElement);
  pop.style.display='none';
  if(hadFocus&&waPopupTrigger?.isConnected)waPopupTrigger.focus();
}
function showWaPopup(evt,a){
  evt.stopPropagation();
  const pop=document.getElementById('waPopup');
  waPopupTrigger=evt.currentTarget;
  const fmt=s=>{if(!s)return'—';try{return new Date(s).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'});}catch(e){return s;}};
  const stMap={ON_SHIFT:'ACTIVE',OFF:'DONE',AUTO_LOGOUT:'AUTO_LOGOUT',SICK_LEAVE:'SICK',EMERGENCY:'EMERGENCY'};
  const stCls=stMap[a.status]||'NOT_CHECKED_IN';
  const locLabel=a=>{
    if(a.actual_work_location==='HOME_OFFICE')return'<span style="color:rgb(var(--st-info-fg))">'+t('loc_home_office')+'</span>';
    if(a.actual_wic_center_id!==null&&a.actual_wic_center_id!==undefined)return'<span style="color:rgb(var(--st-good-fg))">WIC #'+a.actual_wic_center_id+'</span>';
    return'—';
  };
  const pauseLabel=a=>{
    if(!a.pause_minutes||a.pause_minutes<=0)return'—';
    const h=Math.floor(a.pause_minutes/60),m=a.pause_minutes%60;
    return(h?h+'h ':'')+m+'m';
  };
  pop.innerHTML=
    `<div class="pop-name">${a.name}</div>`+
    `<span class="pill ${stCls} pop-status">${t(rawStatusKey(a.status||''))}</span>`+
    `<div class="pop-row"><span class="pop-label">${t('popup_lbl_tl')}</span><span class="pop-val">${a.team_leader||'—'}</span></div>`+
    `<div class="pop-row"><span class="pop-label">${t('popup_lbl_checkin')}</span><span class="pop-val">${fmt(a.checkin)}</span></div>`+
    `<div class="pop-row"><span class="pop-label">${t('popup_lbl_checkout')}</span><span class="pop-val">${fmt(a.checkout)}</span></div>`+
    `<div class="pop-row"><span class="pop-label">${t('popup_lbl_location')}</span><span class="pop-val">${locLabel(a)}</span></div>`+
    (a.pause_minutes>0?`<div class="pop-row"><span class="pop-label">${t('popup_lbl_pause')}</span><span class="pop-val" style="color:rgb(var(--st-neutral-fg))">${pauseLabel(a)}</span></div>`:'');
  const close=document.createElement('button');close.className='icon-btn';close.textContent='×';
  close.setAttribute('aria-label',t('nav_close'));close.onclick=closeWaPopup;
  pop.prepend(close);pop.onclick=e=>e.stopPropagation();
  const r=evt.currentTarget.getBoundingClientRect();
  pop.style.display='block';
  const pw=pop.offsetWidth;
  let left=r.left;
  if(left+pw>window.innerWidth-10)left=window.innerWidth-pw-10;
  pop.style.left=Math.max(12,left)+'px';
  pop.style.top=Math.max(12,Math.min(r.bottom+6,window.innerHeight-pop.offsetHeight-12))+'px';
  close.focus();
}
document.addEventListener('click',closeWaPopup);

// WIC Agenten
let wicAgentsData=[];
function loadWicAgents(){
  fetch('/api/wic-agents',{headers:{'X-API-Key':SESSION_TOKEN}})
    .then(r=>r.json())
    .then(d=>{
      wicAgentsData=d;
      document.getElementById('wicAgentsInfo').textContent=d.length+' '+t('wic_centers_label');
      filterWicAgents(document.getElementById('wicAgentsFilter').value);
    })
    .catch(e=>console.error('wicAgents error:',e));
}
function filterWicAgents(q){
  const lq=(q||'').toLowerCase();
  const filtered=!lq?wicAgentsData:wicAgentsData.filter(c=>
    c.city.toLowerCase().includes(lq)||
    [...c.main,...c.backup,...c.regional].some(a=>a.name.toLowerCase().includes(lq))
  );
  renderWicAgents(filtered);
}
function renderWicAgents(centers){
  const body=document.getElementById('wicAgentsBody');
  body.innerHTML='';
  if(!centers||!centers.length){
    body.innerHTML='<tr><td colspan="5" style="text-align:center;color:rgb(var(--text-secondary));padding:20px">'+t('no_data')+'</td></tr>';
    return;
  }
  const fmtT=s=>{try{return s?new Date(s).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'}):''}catch(e){return ''}};
  const chipCls=(a,centerId)=>a.actual_wic_center_id===centerId?'wa-present':'wa-assigned';
  const locDot=(a,centerId)=>{
    // Only show on muted (assigned) chips — the present chip IS the location indicator
    if(!a.checkin||a.actual_wic_center_id===centerId)return'';
    if(a.actual_wic_center_id!==null&&a.actual_wic_center_id!==undefined)
      return' <span title="'+t('wa_elsewhere')+'" style="color:rgb(var(--st-warn-fg));font-size:.75rem">&#9679;</span>';
    if(a.actual_work_location==='HOME_OFFICE')
      return' <span title="'+t('wa_home_office_loc')+'" style="color:rgb(var(--st-info-solid));font-size:.75rem">&#9679;</span>';
    return'';
  };
  const pauseTag=(a,isPresent)=>{
    if(!a.pause_minutes||a.pause_minutes<=0)return'';
    const h=Math.floor(a.pause_minutes/60),m=a.pause_minutes%60;
    const col=isPresent?'inherit':'rgb(var(--st-neutral-fg))';
    return' <small style="color:'+col+'">('+t('wa_pause_lbl')+':'+(h?h+'h':'')+m+'m)</small>';
  };
  const chipLabel=(a,centerId)=>{
    const isPresent=a.actual_wic_center_id===centerId;
    const cin=fmtT(a.checkin);const cout=fmtT(a.checkout);
    const pause=pauseTag(a,isPresent);
    if(isPresent){
      if(cin)return a.name+' <small>'+cin+(cout?'–'+cout:'')+'</small>'+pause;
      return a.name+pause;
    }
    return a.name+locDot(a,centerId);
  };
  const chips=(arr,centerId)=>arr.length
    ?arr.map(a=>`<button class="wa-chip ${chipCls(a,centerId)}" onclick="showWaPopup(event,${JSON.stringify(a).replace(/"/g,'&quot;')})" title="${t('chip_tooltip')}">${chipLabel(a,centerId)}</button>`).join('')
    :'<span style="color:rgb(var(--text-secondary));font-size:.78rem">—</span>';
  centers.forEach(c=>{
    const tr=document.createElement('tr');
    tr.innerHTML=
      '<td><b>'+c.city+'</b>'+(c.location?'<br><span style="color:rgb(var(--text-secondary));font-size:.73rem">'+c.location+'</span>':'')+'</td>'+
      '<td><span class="wa-days">'+(c.hours&&c.hours.length?c.hours.join('<br>'):(c.opening_day||'—'))+'</span></td>'+
      '<td>'+chips(c.main,c.id)+'</td>'+
      '<td>'+chips(c.backup,c.id)+'</td>'+
      '<td>'+chips(c.regional,c.id)+'</td>';
    body.appendChild(tr);
  });
}

// WIC Attendance Report
let wicRptData=[],wicRptView='agent';
function setWicRptToday(){
  const d=new Date().toISOString().slice(0,10);
  document.getElementById('wicRptFrom').value=d;
  document.getElementById('wicRptTo').value=d;
}
function setWicRptWeek(){
  const now=new Date();const day=now.getDay();
  const mon=new Date(now);mon.setDate(now.getDate()-(day===0?6:day-1));
  document.getElementById('wicRptFrom').value=mon.toISOString().slice(0,10);
  document.getElementById('wicRptTo').value=now.toISOString().slice(0,10);
}
function setWicRptView(v){
  wicRptView=v;
  document.getElementById('wicRptBtnAgent').classList.toggle('active',v==='agent');
  document.getElementById('wicRptBtnCenter').classList.toggle('active',v==='center');
  renderWicRpt(wicRptData);
}
async function populateWicRptCenterDropdown(){
  const sel=document.getElementById('wicRptCenter');
  if(sel.options.length>1)return;
  try{
    const r=await fetch('/api/wic-centers',{headers:{'X-API-Key':SESSION_TOKEN}});
    if(!r.ok)return;
    const centers=await r.json();
    centers.sort((a,b)=>a.city.localeCompare(b.city));
    centers.forEach(c=>{const o=document.createElement('option');o.value=c.id;o.textContent=c.city;sel.appendChild(o);});
  }catch(e){console.error('WIC rpt dropdown:',e);}
}
async function loadWicReport(){
  let from=document.getElementById('wicRptFrom').value;
  let to=document.getElementById('wicRptTo').value;
  if(!from||!to){setWicRptToday();from=document.getElementById('wicRptFrom').value;to=document.getElementById('wicRptTo').value;}
  const cid=document.getElementById('wicRptCenter').value;
  let url='/api/wic-attendance?date_from='+from+'&date_to='+to;
  if(cid)url+='&center_id='+cid;
  try{
    const r=await fetch(url,{headers:{'X-API-Key':SESSION_TOKEN}});
    if(!r.ok){showError(t('err_generic')+await r.text());return;}
    wicRptData=await r.json();
    document.getElementById('wicRptInfo').textContent=t('wicr_rows').replace('{{n}}',wicRptData.length);
    renderWicRpt(wicRptData);
  }catch(e){showError(t('err_generic')+e);}
}
function _fmtMin(m){
  if(!m||m<=0)return'—';
  const h=Math.floor(m/60),mins=m%60;
  return(h?h+'h ':'')+mins+'m';
}
function _fmtTS(ts){
  if(!ts)return'—';
  try{return new Date(String(ts).replace(' ','T')).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'});}
  catch(e){return String(ts).slice(11,16)||'—';}
}
function renderWicRpt(rows){
  const head=document.getElementById('wicRptHead');
  const body=document.getElementById('wicRptBody');
  body.innerHTML='';
  if(!rows||!rows.length){
    head.innerHTML='';
    body.innerHTML='<tr><td colspan="8" style="text-align:center;color:rgb(var(--text-secondary));padding:20px">'+t('wicr_no_data')+'</td></tr>';
    return;
  }
  const depCell=r=>r.departure_ts?_fmtTS(r.departure_ts):'<em style="color:rgb(var(--text-secondary))">'+t('wicr_ongoing')+'</em>';
  if(wicRptView==='agent'){
    head.innerHTML='<th>'+t('lbl_date')+'</th><th>'+t('th_full_name')+'</th><th>'+t('th_tl')+'</th><th>'+t('th_wic_center_col')+'</th><th>'+t('th_arrival')+'</th><th>'+t('th_departure')+'</th><th>'+t('th_worked_hours')+'</th><th>'+t('th_pause')+'</th>';
    [...rows].sort((a,b)=>{const n=a.full_name.localeCompare(b.full_name);return n!==0?n:b.event_date.localeCompare(a.event_date);})
    .forEach(r=>{
      const tr=document.createElement('tr');
      tr.innerHTML='<td>'+fmtDate(r.event_date)+'</td><td><b>'+r.full_name+'</b></td><td>'+(r.team_leader||'—')+'</td><td>'+r.center_name+'</td><td>'+_fmtTS(r.arrival_ts)+'</td><td>'+depCell(r)+'</td><td>'+_fmtMin(r.worked_minutes)+'</td><td>'+_fmtMin(r.pause_minutes)+'</td>';
      body.appendChild(tr);
    });
  }else{
    head.innerHTML='<th>'+t('th_wic_center_col')+'</th><th>'+t('lbl_date')+'</th><th>'+t('th_full_name')+'</th><th>'+t('th_tl')+'</th><th>'+t('th_arrival')+'</th><th>'+t('th_departure')+'</th><th>'+t('th_worked_hours')+'</th><th>'+t('th_pause')+'</th>';
    const grp={};
    rows.forEach(r=>{if(!grp[r.center_name])grp[r.center_name]=[];grp[r.center_name].push(r);});
    Object.keys(grp).sort().forEach(cname=>{
      const agents=grp[cname].sort((a,b)=>{const dc=b.event_date.localeCompare(a.event_date);return dc!==0?dc:a.full_name.localeCompare(b.full_name);});
      const hr=document.createElement('tr');
      hr.style.cssText='background:rgb(var(--surface-page));font-weight:700;color:rgb(var(--text-primary));border-top:2px solid rgb(var(--border-strong))';
      hr.innerHTML='<td colspan="8" style="padding:8px 10px">'+cname+' <small style="font-weight:400;color:rgb(var(--text-secondary))">('+agents.length+')</small></td>';
      body.appendChild(hr);
      agents.forEach(r=>{
        const tr=document.createElement('tr');
        tr.innerHTML='<td></td><td>'+fmtDate(r.event_date)+'</td><td><b>'+r.full_name+'</b></td><td>'+(r.team_leader||'—')+'</td><td>'+_fmtTS(r.arrival_ts)+'</td><td>'+depCell(r)+'</td><td>'+_fmtMin(r.worked_minutes)+'</td><td>'+_fmtMin(r.pause_minutes)+'</td>';
        body.appendChild(tr);
      });
    });
  }
}
function exportWicRptCSV(){
  const from=document.getElementById('wicRptFrom').value;
  const to=document.getElementById('wicRptTo').value;
  const cid=document.getElementById('wicRptCenter').value;
  let q='lang='+LANG+'&date_from='+from+'&date_to='+to;
  if(cid)q+='&center_id='+cid;
  window.open('/api/wic-attendance/csv?'+q+'&token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportWicRptXLSX(){
  const from=document.getElementById('wicRptFrom').value;
  const to=document.getElementById('wicRptTo').value;
  const cid=document.getElementById('wicRptCenter').value;
  let q='lang='+LANG+'&date_from='+from+'&date_to='+to;
  if(cid)q+='&center_id='+cid;
  window.open('/api/wic-attendance/xlsx?'+q+'&token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}

// WIC Centers
let allWicCenters=[],lastWicCoverage=null;

async function loadWicCenters(){
  const r=await fetch('/api/wic-centers',{headers:{'X-API-Key':SESSION_TOKEN}});
  if(!r.ok)return;
  allWicCenters=await r.json();
  renderWicCenters();
  populateWicSelect();
}

function renderWicCenters(){
  const body=document.getElementById('wicCentersBody');
  if(!body)return;
  body.innerHTML='';
  if(!allWicCenters.length)emptyTable(body,5);
  allWicCenters.forEach(w=>{
    const monFri=[w.monday,w.tuesday,w.wednesday,w.thursday,w.friday].filter(d=>d&&d!=='Closed');
    const hours=monFri.length?monFri[0]:'-';
    const tr=document.createElement('tr');
    tr.innerHTML='<td><b>'+(w.city||'')+'</b></td>'+
      '<td><small>'+(w.location||'')+'</small></td>'+
      '<td>'+(w.address||'')+'</td>'+
      '<td>'+(hours.length>25?hours.slice(0,25)+'…':hours)+'</td>'+
      '<td>'+
        '<button class="action-btn btn-logout" onclick="editWicCenter('+w.id+')">'+t('btn_edit')+'</button>'+
        '<button class="action-btn" style="background:rgb(var(--st-crit-solid));color:rgb(var(--text-inverse))" onclick="deleteWicCenter('+w.id+')">'+t('btn_delete')+'</button>'+
      '</td>';
    body.appendChild(tr);
  });
}

function populateWicSelect(){
  const sel=document.getElementById('wicSelect');
  if(!sel)return;
  const selected=sel.value;
  while(sel.options.length>1)sel.remove(1);
  allWicCenters.forEach(w=>{
    const o=document.createElement('option');
    o.value=w.id;
    o.text=w.city||'';
    sel.appendChild(o);
  });
  sel.value=selected;
}

function showWicForm(editId){
  document.getElementById('wicFormError').textContent='';
  document.getElementById('wicEditId').value=editId||'';
  if(!editId){
    document.getElementById('wicCity').value='';
    document.getElementById('wicLocation').value='';
    document.getElementById('wicAddress').value='';
    ['wicMon','wicTue','wicWed','wicThu','wicFri'].forEach(i=>document.getElementById(i).value='');
    document.getElementById('wicSat').value=t('val_closed');
    document.getElementById('wicSun').value=t('val_closed');
  }
  document.getElementById('wicForm').showModal();
  document.getElementById('wicCity').focus();
}
function cancelWicForm(){document.getElementById('wicForm').close();}

function editWicCenter(id){
  const w=allWicCenters.find(x=>x.id===id);
  if(!w)return;
  document.getElementById('wicCity').value=w.city||'';
  document.getElementById('wicLocation').value=w.location||'';
  document.getElementById('wicAddress').value=w.address||'';
  document.getElementById('wicMon').value=w.monday||'';
  document.getElementById('wicTue').value=w.tuesday||'';
  document.getElementById('wicWed').value=w.wednesday||'';
  document.getElementById('wicThu').value=w.thursday||'';
  document.getElementById('wicFri').value=w.friday||'';
  document.getElementById('wicSat').value=w.saturday||'Closed';
  document.getElementById('wicSun').value=w.sunday||'Closed';
  showWicForm(id);
}

async function saveWicCenter(){
  const id=document.getElementById('wicEditId').value;
  const payload={
    city:document.getElementById('wicCity').value.trim(),
    location:document.getElementById('wicLocation').value.trim(),
    address:document.getElementById('wicAddress').value.trim(),
    monday:document.getElementById('wicMon').value.trim(),
    tuesday:document.getElementById('wicTue').value.trim(),
    wednesday:document.getElementById('wicWed').value.trim(),
    thursday:document.getElementById('wicThu').value.trim(),
    friday:document.getElementById('wicFri').value.trim(),
    saturday:document.getElementById('wicSat').value.trim(),
    sunday:document.getElementById('wicSun').value.trim()
  };
  if(!payload.city){document.getElementById('wicFormError').textContent=t('err_city_required');document.getElementById('wicCity').focus();return;}
  const button=document.getElementById('wicSaveBtn');
  button.disabled=true;
  document.getElementById('wicFormError').textContent='';
  try{
    await ensureToken();
    const r=await fetch(id?'/api/wic-centers/'+id:'/api/wic-centers',
      {method:id?'PUT':'POST',headers:HEADERS,body:JSON.stringify(payload)});
    if(!r.ok)throw new Error(await r.text());
    cancelWicForm();await loadWicCenters();
  }catch(error){
    const message=t('err_generic')+error.message;
    if(document.getElementById('wicForm').open)document.getElementById('wicFormError').textContent=message;
    else showError(message);
  }
  finally{button.disabled=false;}
}

async function deleteWicCenter(id){
  if(!await confirmAction(t('btn_delete'),t('err_delete_wic'),t('btn_delete'),true))return;
  await ensureToken();
  const r=await fetch('/api/wic-centers/'+id,{method:'DELETE',headers:HEADERS});
  if(!r.ok){showError(t('err_generic')+await r.text());return;}
  loadWicCenters();
}

async function loadWicCoverage(){
  const date=document.getElementById('wicDate').value;
  const wicId=document.getElementById('wicSelect').value;
  if(!date||!wicId){showError(t('err_wic_select_date'));return;}
  await ensureToken();
  const r=await fetch('/api/wic-coverage?date='+date+'&wic_id='+wicId,{headers:{'X-API-Key':SESSION_TOKEN}});
  if(!r.ok){showError(t('err_coverage_load'));return;}
  renderWicCoverage(await r.json());
}

function renderWicCoverage(data){
  lastWicCoverage=data;
  const covered=data.agents.filter(a=>a.covered).length;
  const sample=data.agents[0]||{};
  document.getElementById('wicCoverageInfo').textContent=
    data.wic.name+' — '+data.date+
    (data.hours_str?' — '+(data.hours_str):'')+(data.hours_str===''?' — '+t('info_closed'):'')+
    ' | '+t('info_covered_label')+': '+covered+'/'+data.agents.length;
  const body=document.getElementById('wicCoverageBody');body.innerHTML='';
  if(!data.agents.length)emptyTable(body,7);
  data.agents.forEach(a=>{
    const tr=document.createElement('tr');
    if(a.covered)tr.style.background='rgb(var(--st-good-bg))';
    // option B: routine departure is visually silent — no red background, no pill
    const cin=a.checkin_time?new Date(a.checkin_time).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'}):'--';
    const cout=a.checkout_time?new Date(a.checkout_time).toLocaleTimeString(locale(),{hour:'2-digit',minute:'2-digit'}):'--';
    tr.innerHTML='<td><b>'+a.full_name+'</b></td>'+
      '<td><span class="tl-badge">'+a.team_leader+'</span></td>'+
      '<td>'+cin+'</td><td>'+cout+'</td>'+
      '<td>'+a.wic_open+'</td><td>'+a.wic_close+'</td>'+
      '<td>'+(a.covered?'<span class="pill ACTIVE">'+t('covered_yes')+'</span>':'<span class="pill DONE">'+t('covered_no')+'</span>')+'</td>';
    body.appendChild(tr);
  });
}

function exportWicXlsx(){
  const date=document.getElementById('wicDate').value;
  const wicId=document.getElementById('wicSelect').value;
  if(!date||!wicId){showError(t('err_wic_select_date'));return;}
  window.open('/api/wic-coverage/export/xlsx?date='+date+'&wic_id='+wicId+'&token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}

function applyI18n(){
  document.querySelectorAll('[data-i18n]').forEach(el=>{el.textContent=t(el.dataset.i18n);});
  document.querySelectorAll('[data-i18n-ph]').forEach(el=>{el.placeholder=t(el.dataset.i18nPh);});
  document.querySelectorAll('[data-i18n-aria]').forEach(el=>{el.setAttribute('aria-label',t(el.dataset.i18nAria));});
  document.documentElement.lang=LANG;
  // banners — strip emoji from text
  document.getElementById('emerg-banner').textContent=t('banner_emergency');
  document.getElementById('reconnect-banner').textContent=t('banner_reconnect');
  // mute button label
  updateMuteButton();
  // lang seg-ctrl active state
  document.getElementById('btnDE').classList.toggle('active',LANG==='de');
  document.getElementById('btnEN').classList.toggle('active',LANG==='en');
  document.getElementById('btnDE').setAttribute('aria-pressed',String(LANG==='de'));
  document.getElementById('btnEN').setAttribute('aria-pressed',String(LANG==='en'));
  // page title
  document.title=t('page_title');
  updateSidebar();updatePageHeading();
  // re-render dynamic content
  renderLive(allAgents);
  renderGroupCounts(allAgents);
  if(currentTab==='summary')loadSummary();
  if(currentTab==='import'){loadAgentList();renderWicCenters();}
  if(currentTab==='audit')loadAuditLog();
  if(currentTab==='wicagents')filterWicAgents(document.getElementById('wicAgentsFilter').value);
  if(currentTab==='wicreport'){renderWicRpt(wicRptData);document.getElementById('wicRptInfo').textContent=t('wicr_rows').replace('{{n}}',wicRptData.length);}
  if(currentTab==='worked'){loadWorkedReport();setLaType(laCurrentType);}
  if(currentTab==='wic'&&lastWicCoverage)renderWicCoverage(lastWicCoverage);
}

// Init — fetch a short-lived session token first; the master API key never reaches the browser
async function initDashboard(){
  try{
    const sr=await fetch('/api/session');
    const sd=await sr.json();
    SESSION_TOKEN=sd.token;
    HEADERS['X-API-Key']=SESSION_TOKEN;
  }catch(e){console.error('Session init failed:',e);}
  fetch('/api/attendance',{headers:HEADERS}).then(r=>r.json()).then(d=>{if(Array.isArray(d)){allAgents=d;renderLive(d);updateCounters(d);}}).catch(e=>console.error('Attendance load error:',e));
  connectWS();
  loadTeamDropdowns();
  setThisWeek();
  setWorkedThisWeek();
  document.getElementById('wicDate').value=new Date().toISOString().split('T')[0];
  const _urlTheme=new URLSearchParams(location.search).get('theme');
  const _savedTheme=_urlTheme||localStorage.getItem('kiosk_theme');
  if(_savedTheme==='light'){setThemeMode('light');}
  else{setThemeMode('dark');}
  applyI18n();
  const _urlTab=new URLSearchParams(location.search).get('tab');
  if(_urlTab) setTimeout(()=>switchTab(_urlTab), 300);
  const _urlFilter=new URLSearchParams(location.search).get('filter');
  if(_urlFilter) setTimeout(()=>setLaType(_urlFilter), 1200);
}
initShell();
initDashboard();
// Periodic token refresh — renew SESSION_TOKEN every 7 h so it never goes stale
setInterval(async()=>{
  try{
    const sr=await fetch('/api/session');
    const sd=await sr.json();
    SESSION_TOKEN=sd.token;
    HEADERS['X-API-Key']=SESSION_TOKEN;
  }catch(e){console.warn('Token refresh failed:',e);}
},25200000);
</script>
<div id="err-toast" role="alert">
  <span id="err-toast-msg"></span>
  <button class="icon-btn" onclick="document.getElementById('err-toast').style.display='none'" data-i18n-aria="nav_close">&times;</button>
</div>
</body>
</html>"""

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(): return HTMLResponse(content=DASHBOARD_HTML)

if __name__ == "__main__":
    host = cfg["Server"].get("host","0.0.0.0")
    port = cfg["Server"].getint("port",8000)
    log.info(f"Starting Shift Kiosk Server v2.0 on {host}:{port}")
    uvicorn.run("server:app", host=host, port=port, reload=False)







