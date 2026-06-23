# server.py — Shift Kiosk FastAPI Server
# Language: English / German | Version: 2.0.0

import asyncio, configparser, csv, hashlib, hmac, io, logging, openpyxl, re, time
from datetime import datetime
from typing import Optional, List
import pyodbc, uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Depends, Query, Header, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("C:/ShiftKiosk/server/server.log", encoding="utf-8"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
cfg = configparser.ConfigParser()
cfg.read("C:/ShiftKiosk/server/server_config.ini", encoding="utf-8")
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

def db_insert_status(payload: dict, ip: str) -> int:
    conn = get_conn(); cur = conn.cursor()
    # resolve agent_id by windows_username
    agent_id = None
    if payload.get("agent_username"):
        cur.execute("SELECT id FROM agents WHERE windows_username=? AND active=1", payload["agent_username"])
        row = cur.fetchone()
        if row: agent_id = row[0]
    cur.execute(
        """INSERT INTO status_log
           (agent_username,agent_hostname,status,note,agent_timestamp,ip_address,agent_id)
           OUTPUT INSERTED.id VALUES (?,?,?,?,?,?,?)""",
        payload["agent_username"], payload["agent_hostname"],
        payload["status"], payload.get("note",""), payload["timestamp"], ip, agent_id)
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
    q = "SELECT * FROM status_log WHERE 1=1"; p = []
    if filter_date: q += " AND CAST(server_received AS DATE)=?"; p.append(filter_date)
    if filter_status: q += " AND status=?"; p.append(filter_status)
    q += " ORDER BY server_received DESC"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_stats() -> dict:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT status,COUNT(*) FROM vw_current_status GROUP BY status")
    stats = {r[0]:r[1] for r in cur.fetchall()}; conn.close(); return stats

def db_get_shift_summary(filter_date) -> list:
    conn = get_conn(); cur = conn.cursor()
    q = "SELECT * FROM vw_shift_summary WHERE 1=1"; p = []
    if filter_date: q += " AND work_date=?"; p.append(filter_date)
    else: q += " AND work_date=CAST(GETDATE() AS DATE)"
    q += " ORDER BY agent_username"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_attendance(filter_date=None, filter_tl=None) -> list:
    conn = get_conn(); cur = conn.cursor()
    # d is the SQL date expression; when a specific date is given, use a ? parameter
    # (appears 5 times in subqueries so dp has 5 copies of filter_date)
    if filter_date:
        d = "CAST(? AS DATE)"
        dp = [filter_date] * 5
    else:
        d = "CAST(GETDATE() AS DATE)"
        dp = []
    q = """SELECT a.id AS agent_id, a.full_name, a.team_leader, a.windows_username,
           a.employee_id, a.location,
           {d} AS work_date,
           sl.status AS current_status, sl.agent_timestamp AS last_event_time,
           first_on.agent_timestamp AS checkin_time,
           last_off.agent_timestamp AS checkout_time,
           CASE
             WHEN sl.status IN ('OFF','AUTO_LOGOUT') THEN 'DONE'
             WHEN sl.status='EMERGENCY' THEN 'EMERGENCY'
             WHEN sl.status='SICK_LEAVE' THEN 'SICK'
             WHEN sl.status='ON_SHIFT' THEN 'ACTIVE'
             ELSE 'NOT_CHECKED_IN'
           END AS attendance_status,
           DATEDIFF(MINUTE, first_on.agent_timestamp,
             ISNULL(last_off.agent_timestamp, GETDATE())) AS minutes_on_shift,
           sl.note AS status_note,
           ISNULL(sl.emergency_acked, 0) AS emergency_acked,
           sl.emergency_acked_by, sl.id AS status_log_id
           FROM agents a
           LEFT JOIN (
             SELECT agent_username, agent_id, status, agent_timestamp, note,
                    emergency_acked, emergency_acked_by, id,
                    ROW_NUMBER() OVER (PARTITION BY agent_username ORDER BY agent_timestamp DESC, id DESC) AS rn
             FROM status_log
             WHERE CAST(agent_timestamp AS DATE) = {d}
           ) sl ON (a.windows_username=sl.agent_username OR a.id=sl.agent_id) AND sl.rn=1
           LEFT JOIN (
             SELECT agent_username, agent_id, MIN(agent_timestamp) AS agent_timestamp
             FROM status_log WHERE status='ON_SHIFT'
             AND CAST(agent_timestamp AS DATE)={d}
             GROUP BY agent_username, agent_id
           ) first_on ON (a.windows_username=first_on.agent_username OR a.id=first_on.agent_id)
           LEFT JOIN (
             SELECT agent_username, agent_id, MAX(agent_timestamp) AS agent_timestamp
             FROM status_log WHERE status IN ('OFF','AUTO_LOGOUT')
             AND CAST(agent_timestamp AS DATE)={d}
             GROUP BY agent_username, agent_id
           ) last_off ON (a.windows_username=last_off.agent_username OR a.id=last_off.agent_id)
           LEFT JOIN (
             SELECT agent_username, agent_id, MAX(agent_timestamp) AS agent_timestamp
             FROM status_log WHERE status='ON_SHIFT'
             AND CAST(agent_timestamp AS DATE)={d}
             GROUP BY agent_username, agent_id
           ) last_on ON (a.windows_username=last_on.agent_username OR a.id=last_on.agent_id)
           WHERE a.active=1""".format(d=d)
    p = dp[:]
    if filter_tl: q += " AND a.team_leader=?"; p.append(filter_tl)
    q += " ORDER BY CASE WHEN first_on.agent_timestamp IS NULL THEN 0 ELSE 1 END, a.full_name"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_teams() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT DISTINCT team_leader FROM agents WHERE active=1 AND team_leader IS NOT NULL AND team_leader != '' ORDER BY team_leader")
    teams = [r[0] for r in cur.fetchall()]; conn.close(); return teams

def db_get_agents(filter_tl=None, active_only=True) -> list:
    conn = get_conn(); cur = conn.cursor()
    q = "SELECT * FROM agents WHERE 1=1"
    p = []
    if active_only: q += " AND active=1"
    if filter_tl: q += " AND team_leader=?"; p.append(filter_tl)
    q += " ORDER BY full_name"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_audit_log() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""SELECT ma.*, a.full_name AS agent_full_name
                   FROM manual_actions ma
                   JOIN agents a ON ma.agent_id=a.id
                   ORDER BY ma.performed_at DESC""")
    rows = _rows(cur); conn.close(); return rows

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
    conn.close()

def db_get_wic_centers() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT * FROM wic_centers WHERE active=1 ORDER BY city, location")
    rows = _rows(cur); conn.close(); return rows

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
    cur.execute("""
        SELECT a.full_name, a.team_leader,
               first_on.agent_timestamp AS checkin_time,
               last_off.agent_timestamp AS checkout_time
        FROM agents a
        LEFT JOIN (
          SELECT agent_username, agent_id, MIN(agent_timestamp) AS agent_timestamp
          FROM status_log WHERE status='ON_SHIFT'
          AND CAST(agent_timestamp AS DATE) = CAST(? AS DATE)
          GROUP BY agent_username, agent_id
        ) first_on ON (a.windows_username=first_on.agent_username OR a.id=first_on.agent_id)
        LEFT JOIN (
          SELECT agent_username, agent_id, MAX(agent_timestamp) AS agent_timestamp
          FROM status_log WHERE status IN ('OFF','AUTO_LOGOUT')
          AND CAST(agent_timestamp AS DATE) = CAST(? AS DATE)
          GROUP BY agent_username, agent_id
        ) last_off ON (a.windows_username=last_off.agent_username OR a.id=last_off.agent_id)
        WHERE a.active=1
        ORDER BY a.full_name
    """, filter_date, filter_date)
    agents = []
    for row in cur.fetchall():
        full_name, team_leader, checkin_dt, checkout_dt = row
        covered = False
        if checkin_dt and checkout_dt and wic_open_min is not None:
            cin_min  = checkin_dt.hour  * 60 + checkin_dt.minute
            cout_min = checkout_dt.hour * 60 + checkout_dt.minute
            covered  = cin_min <= wic_open_min and cout_min >= wic_close_min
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

        if idx_name is None or idx_tl is None:
            errors.append(f"Sheet '{sheet_name}': Missing required columns (name/team leader)")
            continue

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

                # Clean up N/A values
                _na = ('#N/A', 'N/A', 'None', 'nan', '')
                if emp_id  in _na: emp_id  = ''
                if loc     in _na: loc     = ''
                if eng     in _na: eng     = ''
                if win_usr in _na: win_usr = ''

                # Check if agent exists
                existing = None
                if emp_id:
                    cur.execute("SELECT id FROM agents WHERE employee_id=?", emp_id)
                    existing = cur.fetchone()
                if not existing:
                    cur.execute("SELECT id FROM agents WHERE first_name=? AND last_name=?", first, last)
                    existing = cur.fetchone()

                if existing:
                    cur.execute("""UPDATE agents SET team_leader=?,location=?,engagement=?,
                                   updated_at=GETDATE() WHERE id=?""",
                                tl, loc, eng, existing[0])
                    updated += 1
                else:
                    cur.execute("""INSERT INTO agents
                                   (first_name,last_name,team_leader,employee_id,
                                    windows_username,location,engagement,active)
                                   VALUES (?,?,?,?,?,?,?,1)""",
                                first, last, tl, emp_id, win_usr, loc, eng)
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
    x_api_key: Optional[str] = Header(None),
    token: Optional[str] = Query(None)
):
    key = x_api_key or token
    if key and (key == API_KEY or _verify_session_token(key)):
        return
    raise HTTPException(status_code=401, detail="Invalid API key")

class StatusPayload(BaseModel):
    agent_username: str; agent_hostname: str; status: str
    note: str = ""; timestamp: str; client_version: str = "2.0.0"

class ManualActionPayload(BaseModel):
    agent_id: int; performed_by: str; note: str = ""

class AckPayload(BaseModel):
    acked_by: str

class WicCenterPayload(BaseModel):
    city: str
    location: str = ""; address: str = ""
    monday: str = ""; tuesday: str = ""; wednesday: str = ""; thursday: str = ""
    friday: str = ""; saturday: str = ""; sunday: str = ""

VALID_STATUSES = {"ON_SHIFT","SICK_LEAVE","OFF","EMERGENCY","AUTO_LOGOUT"}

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
async def receive_status(payload: StatusPayload):
    if payload.status not in VALID_STATUSES:
        raise HTTPException(400, f"Invalid status: {payload.status}")
    data = payload.dict()
    agent_info = get_agent_info(payload.agent_username)
    data.update(agent_info)
    row_id = db_insert_status(data, "")
    log.info(f"Status: {payload.agent_username} -> {payload.status}")
    attendance = db_get_attendance()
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
async def get_agents(tl: Optional[str]=Query(None), active: bool=Query(True)):
    return db_get_agents(tl, active)

@app.get("/api/teams")
async def get_teams():
    return db_get_teams()

@app.get("/api/attendance")
async def get_attendance(date: Optional[str]=Query(None), tl: Optional[str]=Query(None)):
    try:
        return db_get_attendance(date, tl)
    except Exception as e:
        log.error(f"get_attendance error: {e}")
        return []

@app.post("/api/manual-checkin", dependencies=[Depends(verify_api_key)])
async def manual_checkin(payload: ManualActionPayload):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT full_name, windows_username, team_leader FROM agents WHERE id=? AND active=1", payload.agent_id)
    agent = cur.fetchone()
    if not agent: raise HTTPException(404, "Agent not found")
    full_name, win_usr, tl = agent
    note = f"Manual check-in by {payload.performed_by} / Manuell durch {payload.performed_by}"
    cur.execute("""INSERT INTO status_log (agent_username,agent_hostname,status,note,agent_timestamp,agent_id)
                   VALUES (?,?,?,?,?,?)""", win_usr or full_name, 'MANUAL', 'ON_SHIFT', note, datetime.now(), payload.agent_id)
    cur.execute("INSERT INTO manual_actions (agent_id,action,performed_by,note) VALUES (?,?,?,?)",
                payload.agent_id, 'MANUAL_CHECKIN', payload.performed_by, note)
    conn.commit(); conn.close()
    log.info(f"Manual checkin: {full_name} by {payload.performed_by}")
    attendance = db_get_attendance()
    await manager.broadcast({"type":"manual_action","data":{"agent_id":payload.agent_id,"action":"MANUAL_CHECKIN"},"agents":attendance,"stats":db_get_stats()})
    return {"success":True}

@app.post("/api/manual-logout", dependencies=[Depends(verify_api_key)])
async def manual_logout(payload: ManualActionPayload):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT full_name, windows_username, team_leader FROM agents WHERE id=? AND active=1", payload.agent_id)
    agent = cur.fetchone()
    if not agent: raise HTTPException(404, "Agent not found")
    full_name, win_usr, tl = agent
    note = f"Manual logout by {payload.performed_by} / Manuell durch {payload.performed_by}"
    cur.execute("""INSERT INTO status_log (agent_username,agent_hostname,status,note,agent_timestamp,agent_id)
                   VALUES (?,?,?,?,?,?)""", win_usr or full_name, 'MANUAL', 'OFF', note, datetime.now(), payload.agent_id)
    cur.execute("INSERT INTO manual_actions (agent_id,action,performed_by,note) VALUES (?,?,?,?)",
                payload.agent_id, 'MANUAL_LOGOUT', payload.performed_by, note)
    conn.commit(); conn.close()
    log.info(f"Manual logout: {full_name} by {payload.performed_by}")
    attendance = db_get_attendance()
    await manager.broadcast({"type":"manual_action","data":{"agent_id":payload.agent_id,"action":"MANUAL_LOGOUT"},"agents":attendance,"stats":db_get_stats()})
    return {"success":True}

@app.post("/api/emergency/ack/{status_log_id}", dependencies=[Depends(verify_api_key)])
async def ack_emergency(status_log_id: int, payload: AckPayload):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""UPDATE status_log SET emergency_acked=1, emergency_acked_by=?, emergency_acked_at=GETDATE()
                   WHERE id=?""", payload.acked_by, status_log_id)
    cur.execute("SELECT agent_id FROM status_log WHERE id=?", status_log_id)
    row = cur.fetchone()
    conn.commit(); conn.close()
    if row and row[0]:
        manual_payload = ManualActionPayload(agent_id=row[0], performed_by=payload.acked_by, note="Emergency acknowledged")
        await manual_logout(manual_payload)
    log.info(f"Emergency acked: id={status_log_id} by {payload.acked_by}")
    attendance = db_get_attendance()
    await manager.broadcast({"type":"emergency_acked","data":{"id":status_log_id,"acked_by":payload.acked_by},"agents":attendance,"stats":db_get_stats()})
    data = {"agent_username":"","status":"EMERGENCY_ACKED","timestamp":datetime.now().isoformat(),
            "note":f"Acknowledged by {payload.acked_by}","full_name":"","team_leader":""}
    asyncio.create_task(send_teams(data, f"Emergency Acknowledged by {payload.acked_by}"))
    return {"success":True}

@app.get("/api/audit-log", dependencies=[Depends(verify_api_key)])
async def get_audit_log(): return db_get_audit_log()

@app.get("/api/history", dependencies=[Depends(verify_api_key)])
async def get_history(date: Optional[str]=Query(None), status: Optional[str]=Query(None)):
    return db_get_history(date, status)

@app.get("/api/stats", dependencies=[Depends(verify_api_key)])
async def get_stats(): return db_get_stats()

@app.get("/api/summary", dependencies=[Depends(verify_api_key)])
async def get_summary(date: Optional[str]=Query(None)):
    return db_get_shift_summary(date)

@app.get("/api/export/csv", dependencies=[Depends(verify_api_key)])
async def export_csv(date: Optional[str]=Query(None), status: Optional[str]=Query(None)):
    rows = db_get_history(date, status)
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=rows[0].keys())
        w.writeheader(); w.writerows(rows)
    out.seek(0)
    fn = f"shift_export_{date or 'all'}_{status or 'all'}.csv"
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition":f"attachment; filename={fn}"})

@app.get("/api/export/attendance/csv", dependencies=[Depends(verify_api_key)])
async def export_attendance_csv(tl: Optional[str]=Query(None)):
    rows = db_get_attendance(filter_tl=tl)
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=rows[0].keys())
        w.writeheader(); w.writerows(rows)
    out.seek(0)
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition":"attachment; filename=attendance.csv"})

@app.get("/api/export/summary/csv", dependencies=[Depends(verify_api_key)])
async def export_summary_csv(date: Optional[str]=Query(None)):
    rows = db_get_shift_summary(date)
    _LABELS = {
        "agent_username": "Agent / Agent",
        "agent_hostname": "Hostname / Hostname",
        "work_date": "Date / Datum",
        "shift_start": "Start / Beginn",
        "shift_end": "End / Ende",
        "duration_minutes": "Duration (min) / Dauer (min)",
        "was_auto_logout": "Auto Logout / Auto Abmeldung",
    }
    out = io.StringIO()
    if rows:
        relabeled = [{_LABELS.get(k, k): v for k, v in r.items()} for r in rows]
        w = csv.DictWriter(out, fieldnames=relabeled[0].keys())
        w.writeheader(); w.writerows(relabeled)
    out.seek(0)
    fn = f"shift_summary_{date or 'today'}.csv"
    return StreamingResponse(io.BytesIO(out.getvalue().encode("utf-8-sig")),
        media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/agents/export/csv", dependencies=[Depends(verify_api_key)])
async def export_agents_csv(tl: Optional[str]=Query(None), active: bool=Query(True)):
    rows = db_get_agents(tl, active)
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

@app.get("/api/wic-coverage", dependencies=[Depends(verify_api_key)])
async def get_wic_coverage(date: str = Query(...), wic_id: int = Query(...)):
    result = db_get_wic_coverage(date, wic_id)
    if result is None: raise HTTPException(404, "WIC center not found")
    return result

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
async def export_worked_report_xlsx():
    from openpyxl.styles import Font
    conn = get_conn(); cur = conn.cursor()
    cur.execute("""
        SELECT
          COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, agent_timestamp) >= CAST(GETDATE() AS DATE)
                              THEN agent_username END),
          COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, agent_timestamp) >= DATEADD(DAY,-7,CAST(GETDATE() AS DATE))
                              THEN agent_username END),
          COUNT(DISTINCT agent_username)
        FROM status_log
        WHERE status='ON_SHIFT'
        AND TRY_CONVERT(datetime2, agent_timestamp) >= DATEADD(DAY,-14,CAST(GETDATE() AS DATE))
    """)
    r = cur.fetchone()
    today_n, d7_n, d14_n = r[0], r[1], r[2]
    cur.execute("""
        SELECT sl.agent_username,
               MAX(COALESCE(a.full_name, sl.agent_username)) AS full_name,
               MAX(COALESCE(a.team_leader, '')) AS team_leader,
               COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, sl.agent_timestamp) >= CAST(GETDATE() AS DATE)
                                   THEN CAST(TRY_CONVERT(datetime2, sl.agent_timestamp) AS DATE) END),
               COUNT(DISTINCT CASE WHEN TRY_CONVERT(datetime2, sl.agent_timestamp) >= DATEADD(DAY,-7,CAST(GETDATE() AS DATE))
                                   THEN CAST(TRY_CONVERT(datetime2, sl.agent_timestamp) AS DATE) END),
               COUNT(DISTINCT CAST(TRY_CONVERT(datetime2, sl.agent_timestamp) AS DATE))
        FROM status_log sl
        LEFT JOIN agents a ON (sl.agent_username = a.windows_username OR sl.agent_id = a.id)
        WHERE sl.status='ON_SHIFT'
        AND TRY_CONVERT(datetime2, sl.agent_timestamp) >= DATEADD(DAY,-14,CAST(GETDATE() AS DATE))
        GROUP BY sl.agent_username
        ORDER BY sl.agent_username
    """)
    detail = cur.fetchall()
    conn.close()
    bold = Font(bold=True)
    wb = openpyxl.Workbook()
    ws1 = wb.active; ws1.title = "Summary"
    ws1.append(["Period / Zeitraum", "Agents worked / Agenten gearbeitet"])
    for cell in ws1[1]: cell.font = bold
    ws1.append(["Today / Heute", today_n])
    ws1.append(["Last 7 days / Letzte 7 Tage", d7_n])
    ws1.append(["Last 14 days / Letzte 14 Tage", d14_n])
    ws2 = wb.create_sheet("Detail 14d")
    ws2.append(["Agent / Agent", "Full Name / Name", "Team Leader / TL",
                "Today / Heute", "Last 7d / Letzte 7T", "Last 14d / Letzte 14T"])
    for cell in ws2[1]: cell.font = bold
    for row in detail:
        ws2.append([row[0], row[1] or "", row[2] or "", row[3], row[4], row[5]])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    fn = f"Worked_Report_{datetime.now().strftime('%Y-%m-%d')}.xlsx"
    return StreamingResponse(out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={fn}"})

@app.get("/api/agents-template")
async def agents_template():
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Agents"
    ws.append(["first_name","last_name","team_leader","employee_id","windows_username","active"])
    ws.append(["John","Doe","Maria Schmidt","EMP-0001","john.doe",1])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    return StreamingResponse(out, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":"attachment; filename=agents_template.xlsx"})

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        attendance = db_get_attendance()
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
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Shift Kiosk Dashboard - Infosys E.ON</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',sans-serif;background:#0D1117;color:#e0e0e0;font-size:14px}
header{background:#161B22;padding:12px 20px;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #30363D}
header h1{font-size:1.2rem;color:#fff}
.header-right{display:flex;align-items:center;gap:12px}
#clock{font-size:.85rem;color:#8B949E}
.counters{display:flex;gap:10px;padding:12px 20px;flex-wrap:wrap;background:#0D1117;border-bottom:1px solid #21262D}
.counter{padding:10px 16px;border-radius:8px;font-weight:700;font-size:.85rem;min-width:120px;text-align:center;cursor:pointer;transition:opacity .2s}
.counter:hover{opacity:.8}
.c-on{background:#00C85118;border:2px solid #00C851;color:#00C851}
.c-sick{background:#FFD60018;border:2px solid #FFD600;color:#FFD600}
.c-off{background:#2196F318;border:2px solid #2196F3;color:#2196F3}
.c-emerg{background:#FF174418;border:2px solid #FF1744;color:#FF1744}
.c-notchecked{background:#55555518;border:2px solid #666;color:#aaa}
#emerg-banner{display:none;background:#FF1744;color:#fff;padding:10px 20px;font-weight:700;animation:blink 1s infinite;cursor:pointer}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.5}}
#reconnect-banner{display:none;background:#FFD600;color:#000;padding:8px 20px;font-weight:700}
.toolbar{padding:8px 20px;display:flex;gap:8px;flex-wrap:wrap;align-items:center;background:#161B22;border-bottom:1px solid #30363D}
.toolbar select,.toolbar input{background:#0D1117;border:1px solid #30363D;color:#e0e0e0;padding:5px 10px;border-radius:6px;font-size:.85rem}
.toolbar button{background:#21262D;border:1px solid #30363D;color:#e0e0e0;padding:5px 12px;border-radius:6px;cursor:pointer;font-size:.85rem}
.toolbar button:hover{background:#30363D}
.btn-primary{background:#2196F3!important;border-color:#2196F3!important;color:#fff!important}
.tabs{display:flex;padding:0 20px;background:#161B22;border-bottom:1px solid #30363D}
.tab{padding:10px 18px;cursor:pointer;border-bottom:3px solid transparent;color:#8B949E;font-size:.85rem}
.tab.active{color:#fff;border-bottom-color:#2196F3}
.tab-content{display:none}.tab-content.active{display:block}
table{width:100%;border-collapse:collapse}
thead th{background:#161B22;padding:8px 14px;text-align:left;border-bottom:1px solid #30363D;font-size:.78rem;color:#8B949E;white-space:nowrap;position:sticky;top:0;z-index:1}
tbody tr{border-bottom:1px solid #21262D;transition:background .15s}
tbody tr:hover{background:#161B2266}
td{padding:7px 14px;font-size:.82rem}
.pill{padding:2px 9px;border-radius:10px;font-size:.74rem;font-weight:700;white-space:nowrap}
.ON_SHIFT,.ACTIVE{background:#00C85120;color:#00C851;border:1px solid #00C851}
.SICK_LEAVE,.SICK{background:#FFD60020;color:#FFD600;border:1px solid #FFD600}
.OFF,.DONE{background:#2196F320;color:#2196F3;border:1px solid #2196F3}
.EMERGENCY{background:#FF174420;color:#FF1744;border:1px solid #FF1744;animation:blink 1.5s infinite}
.AUTO_LOGOUT{background:#FF174420;color:#FF1744;border:1px solid #FF1744}
.NOT_CHECKED_IN{background:#55555520;color:#aaa;border:1px solid #666}
tr.emergency-row{background:#FF174410}
tr.not-checked-row{background:#1a1a1a}
.warn-icon{color:#FFD600;font-size:.85rem}
.action-btn{padding:3px 10px;border-radius:5px;border:none;cursor:pointer;font-size:.75rem;font-weight:600;margin-left:4px}
.btn-checkin{background:#00C851;color:#000}
.btn-logout{background:#2196F3;color:#fff}
.btn-ack{background:#FF1744;color:#fff;animation:blink 1s infinite}
.mute-btn,.icon-btn{background:#21262D;border:1px solid #30363D;color:#e0e0e0;padding:5px 10px;border-radius:6px;cursor:pointer;font-size:.82rem}
.section-title{padding:10px 20px;font-weight:700;color:#8B949E;font-size:.8rem;text-transform:uppercase;letter-spacing:.5px;background:#0D1117;border-bottom:1px solid #21262D}
.import-box{padding:20px;max-width:600px}
.import-box h3{color:#fff;margin-bottom:12px}
.import-box input[type=file]{display:block;margin:10px 0;color:#e0e0e0}
.result-box{margin-top:12px;padding:12px;background:#161B22;border-radius:6px;border:1px solid #30363D}
.err-list{color:#FF1744;margin-top:8px;font-size:.8rem}
.tl-badge{display:inline-block;padding:2px 8px;border-radius:10px;background:#2196F318;color:#2196F3;font-size:.74rem;border:1px solid #2196F340}
.performed-by-input{background:#0D1117;border:1px solid #30363D;color:#e0e0e0;padding:4px 8px;border-radius:5px;font-size:.8rem;width:160px}
/* ---- Light Mode ---- */
body.light{background:#f6f8fa;color:#24292f}
body.light header{background:#ffffff;border-bottom-color:#d0d7de}
body.light header h1{color:#24292f}
body.light #clock{color:#57606a}
body.light .counters{background:#f6f8fa;border-bottom-color:#d0d7de}
body.light .toolbar{background:#f0f0f0;border-bottom-color:#d0d7de}
body.light .toolbar select,body.light .toolbar input{background:#ffffff;border-color:#d0d7de;color:#24292f}
body.light .toolbar button{background:#e8eaed;border-color:#d0d7de;color:#24292f}
body.light .tabs{background:#f0f0f0;border-bottom-color:#d0d7de}
body.light .tab{color:#57606a}
body.light .tab.active{color:#0969da;border-bottom-color:#0969da}
body.light thead th{background:#f0f6fc;border-bottom-color:#d0d7de;color:#57606a}
body.light tbody tr{border-bottom-color:#eaeef2}
body.light tbody tr:hover{background:#f0f6fc}
body.light tr.not-checked-row{background:#fafafa}
body.light .mute-btn,body.light .icon-btn,body.light #themeBtn{background:#e8eaed;border-color:#d0d7de;color:#24292f}
body.light .section-title{background:#f6f8fa;border-bottom-color:#d0d7de;color:#57606a}
body.light .result-box{background:#ffffff;border-color:#d0d7de}
body.light .performed-by-input{background:#ffffff;border-color:#d0d7de;color:#24292f}
body.light .tl-badge{background:#0969da18;color:#0969da;border-color:#0969da40}
body.light .import-box h3{color:#24292f}
body.light .import-box p{color:#57606a}
.wic-form-panel{padding:16px 20px;background:#161B22;border-bottom:1px solid #30363D}
.wic-form-panel label{font-size:.82rem;display:flex;flex-direction:column;gap:4px;color:#e0e0e0}
.form-input{background:#0D1117;border:1px solid #30363D;color:#e0e0e0;padding:5px 10px;border-radius:6px;font-size:.85rem}
body.light .wic-form-panel{background:#f0f0f0;border-bottom-color:#d0d7de}
body.light .wic-form-panel label{color:#24292f}
body.light .form-input{background:#ffffff;border-color:#d0d7de;color:#24292f}
</style>
</head>
<body>
<header>
  <h1>&#128202; Shift Kiosk Dashboard &mdash; Infosys E.ON</h1>
  <div class="header-right">
    <button class="mute-btn" id="muteBtn" onclick="toggleMute()">Mute / Ton aus</button>
    <button class="mute-btn" id="themeBtn" onclick="toggleTheme()">&#9728;&#65039; Hell</button>
    <button class="icon-btn" onclick="refreshData()">&#8635; Refresh / Aktualisieren</button>
    <span id="clock"></span>
  </div>
</header>
<div id="emerg-banner" onclick="switchTab('live')">&#128680; EMERGENCY / NOTFALL &mdash; click to view / klicken zum Anzeigen</div>
<div id="reconnect-banner">&#9888; Connection lost / Verbindung getrennt &mdash; reconnecting / wird wiederhergestellt...</div>
<div class="counters">
  <div class="counter c-on" onclick="filterByStatus('ACTIVE')">On Shift / Im Dienst<br><span id="cnt-on">0</span></div>
  <div class="counter c-sick" onclick="filterByStatus('SICK')">Sick / Krank<br><span id="cnt-sick">0</span></div>
  <div class="counter c-off" onclick="filterByStatus('DONE')">Off / Abwesend<br><span id="cnt-off">0</span></div>
  <div class="counter c-emerg" onclick="filterByStatus('EMERGENCY')">Emergency / Notfall<br><span id="cnt-emerg">0</span></div>
  <div class="counter c-notchecked" onclick="filterByStatus('NOT_CHECKED_IN')">Not checked in / Nicht eingecheckt<br><span id="cnt-notchecked">0</span></div>
</div>
<div class="tabs">
  <div class="tab active" onclick="switchTab('live')">&#128994; Live / Anwesenheit</div>
  <div class="tab" onclick="switchTab('summary')">&#128337; Schicht / Uebersicht</div>
  <div class="tab" onclick="switchTab('import')">&#128228; Import / Admin</div>
  <div class="tab" onclick="switchTab('audit')">&#128203; Audit / Protokoll</div>
  <div class="tab" onclick="switchTab('wic')">&#127973; WIC Coverage / WIC-Bericht</div>
</div>

<!-- LIVE TAB -->
<div id="tab-live" class="tab-content active">
  <div class="toolbar">
    <label>TL Filter: <select id="tlFilter" onchange="applyTLFilter(this.value)">
      <option value="">All Teams / Alle Teams</option>
    </select></label>
    <label>Status: <select id="statusFilter" onchange="applyStatusFilter(this.value)">
      <option value="">All / Alle</option>
      <option value="NOT_CHECKED_IN">Not Checked In / Nicht eingecheckt</option>
      <option value="ACTIVE">Active / Aktiv</option>
      <option value="SICK">Sick / Krank</option>
      <option value="DONE">Off / Abwesend</option>
      <option value="EMERGENCY">Emergency / Notfall</option>
      <option value="AUTO_LOGOUT">Auto Logout / Auto Abmeldung</option>
    </select></label>
    <label>Agent / Agent: <input type="text" id="agentFilter" oninput="applyAgentFilter(this.value)" placeholder="Search name / Name suchen" style="width:160px"></label>
    <label>Performed by / Durchgefuehrt von:
      <input class="performed-by-input" id="performedBy" placeholder="Your name / Ihr Name" value="Supervisor">
    </label>
    <button onclick="exportAttendanceCSV()">&#128229; Export CSV</button>
    <button onclick="exportWorkedReport()">&#128202; Worked Report / Gearbeitet-Bericht</button>
    <button onclick="showLive()" class="btn-primary">&#128994; Live</button>
    <span id="last-update" style="color:#8B949E;font-size:.78rem;margin-left:8px"></span>
  </div>
  <table>
    <thead><tr>
      <th>Full Name / Name</th>
      <th>Team Leader / TL</th>
      <th>Status</th>
      <th>Check-in / Einchecken</th>
      <th>On Shift / Im Dienst</th>
      <th>Check-out / Abmelden</th>
      <th>Note / Notiz</th>
      <th>Actions / Aktionen</th>
    </tr></thead>
    <tbody id="liveBody"></tbody>
  </table>
</div>

<!-- SUMMARY TAB -->
<div id="tab-summary" class="tab-content">
  <div class="toolbar">
    <label>Date / Datum: <input type="date" id="summaryDate" onchange="loadSummary()"></label>
    <button onclick="loadSummary()">Filter</button>
    <button onclick="exportSummaryCSV()">&#128229; Export CSV</button>
  </div>
  <table><thead><tr>
    <th>Agent</th><th>Hostname</th><th>Date / Datum</th>
    <th>Start</th><th>End / Ende</th><th>Duration / Dauer</th><th>Auto Logout / Auto Abmeldung</th>
  </tr></thead><tbody id="summaryBody"></tbody></table>
</div>

<!-- IMPORT TAB -->
<div id="tab-import" class="tab-content">
  <div class="section-title">Agent List / Agentenliste</div>
  <div class="toolbar">
    <label>TL: <select id="agentTLFilter" onchange="loadAgentList()">
      <option value="">All / Alle</option>
    </select></label>
    <label><input type="checkbox" id="showInactive" onchange="loadAgentList()"> Show inactive / Inaktive zeigen</label>
    <button onclick="exportAgentsCSV()">&#128229; Export CSV</button>
  </div>
  <table><thead><tr>
    <th>Full Name / Name</th><th>Team Leader / TL</th><th>Employee ID / Mitarb.-Nr.</th>
    <th>Windows Username / Benutzername</th><th>Location / Standort</th><th>Active / Aktiv</th>
  </tr></thead><tbody id="agentListBody"></tbody></table>
  <div class="section-title">WIC Centers / WIC-Zentren</div>
  <div class="toolbar">
    <button onclick="showWicForm()" class="btn-primary">&#43; Add WIC Center / WIC-Zentrum hinzufuegen</button>
  </div>
  <div id="wicForm" class="wic-form-panel" style="display:none">
    <input type="hidden" id="wicEditId">
    <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end">
      <label>City / Stadt *<input type="text" id="wicCity" class="form-input" placeholder="City / Stadt" style="min-width:160px"></label>
      <label>Location ID / Standort-ID<input type="text" id="wicLocation" class="form-input" placeholder="e.g. DE~45131~Essen~..." style="min-width:240px"></label>
      <label>Address / Adresse<input type="text" id="wicAddress" class="form-input" placeholder="Street / Strasse" style="min-width:200px"></label>
    </div>
    <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;margin-top:8px">
      <label>Mon<input type="text" id="wicMon" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label>Tue<input type="text" id="wicTue" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label>Wed<input type="text" id="wicWed" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label>Thu<input type="text" id="wicThu" class="form-input" placeholder="09:00 - 17:00" style="min-width:140px"></label>
      <label>Fri<input type="text" id="wicFri" class="form-input" placeholder="08:00 - 13:00" style="min-width:140px"></label>
      <label>Sat<input type="text" id="wicSat" class="form-input" placeholder="Closed" style="min-width:110px"></label>
      <label>Sun<input type="text" id="wicSun" class="form-input" placeholder="Closed" style="min-width:110px"></label>
      <div style="display:flex;gap:6px;align-items:flex-end">
        <button onclick="saveWicCenter()" class="btn-primary toolbar button">&#128190; Save / Speichern</button>
        <button onclick="cancelWicForm()" class="toolbar button">Cancel / Abbrechen</button>
      </div>
    </div>
  </div>
  <table><thead><tr>
    <th>City / Stadt</th><th>Location / Standort</th><th>Address / Adresse</th>
    <th>Mon–Fri / Mo–Fr</th><th>Actions / Aktionen</th>
  </tr></thead><tbody id="wicCentersBody"></tbody></table>
</div>

<!-- AUDIT TAB -->
<div id="tab-audit" class="tab-content">
  <div class="toolbar">
    <button onclick="loadAuditLog()">&#8635; Refresh / Aktualisieren</button>
  </div>
  <table><thead><tr>
    <th>Time / Zeit</th><th>Agent</th><th>Action / Aktion</th><th>Performed By / Durchgefuehrt von</th><th>Note / Notiz</th>
  </tr></thead><tbody id="auditBody"></tbody></table>
</div>

<!-- WIC COVERAGE TAB -->
<div id="tab-wic" class="tab-content">
  <div class="toolbar">
    <label>Date / Datum: <input type="date" id="wicDate"></label>
    <label>WIC Center / WIC-Zentrum:
      <select id="wicSelect" style="min-width:200px">
        <option value="">-- Select / Auswaehlen --</option>
      </select>
    </label>
    <button onclick="loadWicCoverage()" class="btn-primary">&#128269; Load / Laden</button>
    <button onclick="exportWicXlsx()">&#128229; Export Excel / Excel exportieren</button>
  </div>
  <div id="wicCoverageInfo" style="padding:8px 20px;font-size:.82rem;color:#8B949E"></div>
  <table><thead><tr>
    <th>Full Name / Name</th><th>Team Leader / TL</th>
    <th>Check-in / Einchecken</th><th>Check-out / Abmelden</th>
    <th>WIC Open / WIC Oeffnung</th><th>WIC Close / WIC Schliessung</th>
    <th>Covered / Abgedeckt</th>
  </tr></thead><tbody id="wicCoverageBody"></tbody></table>
</div>

<script>
let muted=false, liveMode=true, ws, audioCtx;
let allAgents=[], currentTLFilter='', currentStatusFilter='', currentAgentFilter='';
let SESSION_TOKEN = '';
let HEADERS = {'Content-Type':'application/json','X-API-Key':''};

function toggleMute(){muted=!muted;document.getElementById('muteBtn').textContent=muted?'Unmute / Ton an':'Mute / Ton aus';}
function playAlert(){if(muted)return;try{if(!audioCtx)audioCtx=new(window.AudioContext||window.webkitAudioContext)();const o=audioCtx.createOscillator(),g=audioCtx.createGain();o.connect(g);g.connect(audioCtx.destination);o.frequency.value=880;g.gain.setValueAtTime(.4,audioCtx.currentTime);g.gain.exponentialRampToValueAtTime(.001,audioCtx.currentTime+1.2);o.start();o.stop(audioCtx.currentTime+1.2);}catch(e){}}
function updateClock(){document.getElementById('clock').textContent=new Date().toLocaleString('de-DE');}
setInterval(updateClock,1000);updateClock();

function switchTab(name){
  ['live','summary','import','audit','wic'].forEach((t,i)=>{
    document.querySelectorAll('.tab')[i].classList.toggle('active',t===name);
    document.getElementById('tab-'+t).classList.toggle('active',t===name);
  });
  if(name==='summary')loadSummary();
  if(name==='import'){loadAgentList();loadTeamDropdowns();loadWicCenters();}
  if(name==='audit')loadAuditLog();
  if(name==='wic')loadWicCenters();
}

const STATUS_LABELS={
  NOT_CHECKED_IN:'Not Checked In / Nicht eingecheckt',
  ACTIVE:'Active / Aktiv',
  DONE:'Off / Abwesend',
  SICK:'Sick Leave / Krankmeldung',
  EMERGENCY:'Emergency / Notfall',
  AUTO_LOGOUT:'Auto Logout / Auto Abmeldung'
};

function elapsedHHMM(isoStr){
  if(!isoStr)return'';
  const d=Date.now()-new Date(isoStr).getTime();
  if(d<0)return'';
  return Math.floor(d/3600000)+'h '+Math.floor((d%3600000)/60000)+'m';
}

function filterByStatus(s){
  document.getElementById('statusFilter').value=s;
  currentStatusFilter=s;
  renderLive(allAgents);
}

function applyTLFilter(v){currentTLFilter=v;renderLive(allAgents);}
function applyStatusFilter(v){currentStatusFilter=v;renderLive(allAgents);}
function applyAgentFilter(v){currentAgentFilter=v;renderLive(allAgents);}
function toggleTheme(){
  const isLight=document.body.classList.toggle('light');
  document.getElementById('themeBtn').textContent=isLight?'\\u{1F319} Dunkel':'☀️ Hell';
  localStorage.setItem('kiosk_theme',isLight?'light':'dark');
}

function renderLive(agents){
  allAgents=agents;
  let filtered=agents;
  if(currentTLFilter)filtered=filtered.filter(a=>a.team_leader===currentTLFilter);
  if(currentStatusFilter)filtered=filtered.filter(a=>a.attendance_status===currentStatusFilter);
  if(currentAgentFilter)filtered=filtered.filter(a=>(a.full_name||'').toLowerCase().includes(currentAgentFilter.toLowerCase()));

  const body=document.getElementById('liveBody');
  body.innerHTML='';
  let hasEmerg=false;
  filtered.forEach(a=>{
    const emerg=a.attendance_status==='EMERGENCY'&&!a.emergency_acked;
    if(emerg)hasEmerg=true;
    const tr=document.createElement('tr');
    if(emerg)tr.className='emergency-row';
    else if(a.attendance_status==='NOT_CHECKED_IN')tr.className='not-checked-row';

    const checkin=a.checkin_time?new Date(a.checkin_time).toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'}):'--';
    const checkout=a.checkout_time?new Date(a.checkout_time).toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'}):
      (a.attendance_status==='ACTIVE'?'<em style="color:#8B949E">Active / Aktiv</em>':'--');

    let onShift='--';
    if(a.attendance_status==='ACTIVE'&&a.checkin_time){
      const mins=(Date.now()-new Date(a.checkin_time).getTime())/60000;
      onShift=elapsedHHMM(a.checkin_time)+(mins>480?' <span class="warn-icon">&#9888; 8h+</span>':'');
    }else if(a.attendance_status==='DONE'&&a.minutes_on_shift!=null){
      onShift=Math.floor(a.minutes_on_shift/60)+'h '+(a.minutes_on_shift%60)+'m';
    }

    // Action buttons
    let actions='';
    const pb=document.getElementById('performedBy').value||'Supervisor';
    if(a.attendance_status==='NOT_CHECKED_IN'){
      actions=`<button class="action-btn btn-checkin" onclick="manualCheckin(${a.agent_id})">Check In</button>`;
    }else if(a.attendance_status==='ACTIVE'||a.attendance_status==='SICK'){
      actions=`<button class="action-btn btn-logout" onclick="manualLogout(${a.agent_id})">Log Off</button>`;
    }else if(emerg){
      actions=`<button class="action-btn btn-ack" onclick="ackEmergency(${a.status_log_id})">Acknowledge &amp; Log Off</button>`;
    }

    tr.innerHTML=
      '<td><b>'+a.full_name+'</b></td>'+
      '<td><span class="tl-badge">'+a.team_leader+'</span></td>'+
      '<td><span class="pill '+(a.attendance_status||'')+'">'+( STATUS_LABELS[a.attendance_status]||a.attendance_status||'--')+'</span></td>'+
      '<td>'+checkin+'</td>'+
      '<td>'+onShift+'</td>'+
      '<td>'+checkout+'</td>'+
      '<td style="color:#8B949E;max-width:180px;overflow:hidden;text-overflow:ellipsis">'+((a.attendance_status==='EMERGENCY'||a.attendance_status==='SICK')?a.status_note||'':'')+'</td>'+
      '<td>'+actions+'</td>';
    body.appendChild(tr);
  });

  document.getElementById('emerg-banner').style.display=hasEmerg?'block':'none';
  if(hasEmerg)playAlert();
  document.getElementById('last-update').textContent='Updated: '+new Date().toLocaleTimeString('de-DE');
}

function updateCounters(agents){
  const cnt={};
  agents.forEach(a=>{cnt[a.attendance_status]=(cnt[a.attendance_status]||0)+1;});
  document.getElementById('cnt-on').textContent=cnt['ACTIVE']||0;
  document.getElementById('cnt-sick').textContent=cnt['SICK']||0;
  document.getElementById('cnt-off').textContent=cnt['DONE']||0;
  document.getElementById('cnt-emerg').textContent=cnt['EMERGENCY']||0;
  document.getElementById('cnt-notchecked').textContent=cnt['NOT_CHECKED_IN']||0;
}

async function manualCheckin(agentId){
  const pb=document.getElementById('performedBy').value||'Supervisor';
  if(!confirm('Check in this agent? / Agent einchecken?\\nPerformed by / Durchgefuehrt von: '+pb))return;
  const r=await fetch('/api/manual-checkin',{method:'POST',headers:HEADERS,body:JSON.stringify({agent_id:agentId,performed_by:pb})});
  if(!r.ok)alert('Error: '+await r.text());
  else{setTimeout(refreshData,500);}
}

async function manualLogout(agentId){
  const pb=document.getElementById('performedBy').value||'Supervisor';
  if(!confirm('Log off this agent? / Agent abmelden?\\nPerformed by / Durchgefuehrt von: '+pb))return;
  const r=await fetch('/api/manual-logout',{method:'POST',headers:HEADERS,body:JSON.stringify({agent_id:agentId,performed_by:pb})});
  if(!r.ok)alert('Error: '+await r.text());
  else{setTimeout(refreshData,500);}
}

async function ackEmergency(statusLogId){
  const pb=document.getElementById('performedBy').value||'Supervisor';
  if(!confirm('ACKNOWLEDGE EMERGENCY? / NOTFALL BESTAETIGEN?\\nPerformed by / Durchgefuehrt von: '+pb))return;
  const r=await fetch('/api/emergency/ack/'+statusLogId,{method:'POST',headers:HEADERS,body:JSON.stringify({acked_by:pb})});
  if(!r.ok)alert('Error: '+await r.text());
}

function renderSummary(rows){
  const body=document.getElementById('summaryBody');body.innerHTML='';
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    if(r.was_auto_logout)tr.style.background='#FF174410';
    const dur=r.duration_minutes!=null?Math.floor(r.duration_minutes/60)+'h '+(r.duration_minutes%60)+'m':'<em>Active / Aktiv</em>';
    tr.innerHTML='<td>'+r.agent_username+'</td><td>'+r.agent_hostname+'</td><td>'+(r.work_date||'')+'</td>'+
      '<td>'+(r.shift_start?new Date(r.shift_start).toLocaleString('de-DE'):'--')+'</td>'+
      '<td>'+(r.shift_end?new Date(r.shift_end).toLocaleString('de-DE'):'--')+'</td>'+
      '<td>'+dur+'</td>'+
      '<td>'+(r.was_auto_logout?'<span class="pill AUTO_LOGOUT">Auto Logout</span>':'<span class="pill DONE">Normal</span>')+'</td>';
    body.appendChild(tr);
  });
}

async function loadSummary(){
  const d=document.getElementById('summaryDate').value;
  const r=await fetch('/api/summary?'+(d?'date='+d:''),{headers:{'X-API-Key':SESSION_TOKEN}});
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
  agents.forEach(a=>{
    const tr=document.createElement('tr');
    tr.innerHTML='<td>'+a.full_name+'</td><td>'+a.team_leader+'</td><td>'+a.employee_id+'</td>'+
      '<td>'+a.windows_username+'</td><td>'+a.location+'</td>'+
      '<td>'+(a.active?'<span style="color:#00C851">Active</span>':'<span style="color:#666">Inactive</span>')+'</td>';
    body.appendChild(tr);
  });
}

async function loadTeamDropdowns(){
  const r=await fetch('/api/teams',{headers:{'X-API-Key':SESSION_TOKEN}});
  const teams=await r.json();
  ['tlFilter','agentTLFilter'].forEach(id=>{
    const sel=document.getElementById(id);
    while(sel.options.length>1)sel.remove(1);
    teams.forEach(t=>{const o=document.createElement('option');o.value=t;o.text=t;sel.appendChild(o);});
  });
}

async function loadAuditLog(){
  const r=await fetch('/api/audit-log',{headers:{'X-API-Key':SESSION_TOKEN}});
  const rows=await r.json();
  const body=document.getElementById('auditBody');body.innerHTML='';
  rows.forEach(row=>{
    const tr=document.createElement('tr');
    tr.innerHTML='<td>'+(row.performed_at?new Date(row.performed_at).toLocaleString('de-DE'):'')+'</td>'+
      '<td>'+row.agent_full_name+'</td><td>'+row.action+'</td><td>'+row.performed_by+'</td><td>'+row.note+'</td>';
    body.appendChild(tr);
  });
}

function exportAttendanceCSV(){
  let q=currentTLFilter?'tl='+encodeURIComponent(currentTLFilter):'';
  if(q)q+='&';
  window.open('/api/export/attendance/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportSummaryCSV(){
  const d=document.getElementById('summaryDate').value;
  let q=d?'date='+d+'&':'';
  window.open('/api/export/summary/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportAgentsCSV(){
  const tl=document.getElementById('agentTLFilter').value;
  const inactive=document.getElementById('showInactive').checked;
  let q=tl?'tl='+encodeURIComponent(tl)+'&':'';
  if(inactive)q+='active=false&';
  window.open('/api/agents/export/csv?'+q+'token='+encodeURIComponent(SESSION_TOKEN),'_blank');
}
function exportWorkedReport(){
  window.open('/api/worked-report/xlsx?token='+encodeURIComponent(SESSION_TOKEN),'_blank');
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
  ws.onopen=()=>{document.getElementById('reconnect-banner').style.display='none';};
  ws.onmessage=(e)=>{
    const msg=JSON.parse(e.data);
    if(msg.type==='ping')return;
    if(msg.agents){renderLive(msg.agents);updateCounters(msg.agents);}
    if(msg.teams){
      ['tlFilter','agentTLFilter'].forEach(id=>{
        const sel=document.getElementById(id);
        while(sel.options.length>1)sel.remove(1);
        msg.teams.forEach(t=>{const o=document.createElement('option');o.value=t;o.text=t;sel.appendChild(o);});
      });
    }
  };
  ws.onclose=()=>{document.getElementById('reconnect-banner').style.display='block';setTimeout(connectWS,3000);};
  ws.onerror=()=>ws.close();
}

// WIC Centers
let allWicCenters=[];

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
  allWicCenters.forEach(w=>{
    const monFri=[w.monday,w.tuesday,w.wednesday,w.thursday,w.friday].filter(d=>d&&d!=='Closed');
    const hours=monFri.length?monFri[0]:'-';
    const tr=document.createElement('tr');
    tr.innerHTML='<td><b>'+(w.city||'')+'</b></td>'+
      '<td><small>'+(w.location||'')+'</small></td>'+
      '<td>'+(w.address||'')+'</td>'+
      '<td>'+(hours.length>25?hours.slice(0,25)+'…':hours)+'</td>'+
      '<td>'+
        '<button class="action-btn btn-logout" onclick="editWicCenter('+w.id+')">Edit / Bearbeiten</button>'+
        '<button class="action-btn" style="background:#FF1744;color:#fff" onclick="deleteWicCenter('+w.id+')">Delete / Loeschen</button>'+
      '</td>';
    body.appendChild(tr);
  });
}

function populateWicSelect(){
  const sel=document.getElementById('wicSelect');
  if(!sel)return;
  while(sel.options.length>1)sel.remove(1);
  allWicCenters.forEach(w=>{
    const o=document.createElement('option');
    o.value=w.id;
    o.text=w.city||'';
    sel.appendChild(o);
  });
}

function showWicForm(editId){
  document.getElementById('wicForm').style.display='block';
  document.getElementById('wicEditId').value=editId||'';
  if(!editId){
    document.getElementById('wicCity').value='';
    document.getElementById('wicLocation').value='';
    document.getElementById('wicAddress').value='';
    ['wicMon','wicTue','wicWed','wicThu','wicFri'].forEach(i=>document.getElementById(i).value='');
    document.getElementById('wicSat').value='Closed';
    document.getElementById('wicSun').value='Closed';
  }
}
function cancelWicForm(){document.getElementById('wicForm').style.display='none';}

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
  if(!payload.city){alert('City is required / Stadt ist erforderlich');return;}
  const r=await fetch(id?'/api/wic-centers/'+id:'/api/wic-centers',
    {method:id?'PUT':'POST',headers:HEADERS,body:JSON.stringify(payload)});
  if(!r.ok){alert('Error: '+await r.text());return;}
  cancelWicForm();loadWicCenters();
}

async function deleteWicCenter(id){
  if(!confirm('Delete this WIC center? / WIC-Zentrum loeschen?'))return;
  const r=await fetch('/api/wic-centers/'+id,{method:'DELETE',headers:HEADERS});
  if(!r.ok){alert('Error: '+await r.text());return;}
  loadWicCenters();
}

async function loadWicCoverage(){
  const date=document.getElementById('wicDate').value;
  const wicId=document.getElementById('wicSelect').value;
  if(!date||!wicId){alert('Please select date and WIC center / Datum und WIC-Zentrum auswaehlen');return;}
  const r=await fetch('/api/wic-coverage?date='+date+'&wic_id='+wicId,{headers:{'X-API-Key':SESSION_TOKEN}});
  if(!r.ok){alert('Error loading coverage / Fehler beim Laden');return;}
  renderWicCoverage(await r.json());
}

function renderWicCoverage(data){
  const covered=data.agents.filter(a=>a.covered).length;
  const sample=data.agents[0]||{};
  document.getElementById('wicCoverageInfo').textContent=
    data.wic.name+' — '+data.date+
    (data.hours_str?' — '+(data.hours_str):'')+(data.hours_str===''?' — Closed / Geschlossen':'')+
    ' | Covered / Abgedeckt: '+covered+'/'+data.agents.length;
  const body=document.getElementById('wicCoverageBody');body.innerHTML='';
  data.agents.forEach(a=>{
    const tr=document.createElement('tr');
    if(a.covered)tr.style.background='#00C85110';
    else if(a.checkin_time)tr.style.background='#FF174410';
    const cin=a.checkin_time?new Date(a.checkin_time).toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'}):'--';
    const cout=a.checkout_time?new Date(a.checkout_time).toLocaleTimeString('de-DE',{hour:'2-digit',minute:'2-digit'}):'--';
    tr.innerHTML='<td><b>'+a.full_name+'</b></td>'+
      '<td><span class="tl-badge">'+a.team_leader+'</span></td>'+
      '<td>'+cin+'</td><td>'+cout+'</td>'+
      '<td>'+a.wic_open+'</td><td>'+a.wic_close+'</td>'+
      '<td><span class="pill '+(a.covered?'ACTIVE':'EMERGENCY')+'">'+
        (a.covered?'YES / JA':'NO / NEIN')+'</span></td>';
    body.appendChild(tr);
  });
}

function exportWicXlsx(){
  const date=document.getElementById('wicDate').value;
  const wicId=document.getElementById('wicSelect').value;
  if(!date||!wicId){alert('Please select date and WIC center / Datum und WIC-Zentrum auswaehlen');return;}
  window.open('/api/wic-coverage/export/xlsx?date='+date+'&wic_id='+wicId+'&token='+encodeURIComponent(SESSION_TOKEN),'_blank');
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
  document.getElementById('wicDate').value=new Date().toISOString().split('T')[0];
  const _savedTheme=localStorage.getItem('kiosk_theme');
  if(_savedTheme==='light'){document.body.classList.add('light');document.getElementById('themeBtn').textContent='\\u{1F319} Dunkel';}
}
initDashboard();
</script>
</body>
</html>"""

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(): return HTMLResponse(content=DASHBOARD_HTML)

if __name__ == "__main__":
    host = cfg["Server"].get("host","0.0.0.0")
    port = cfg["Server"].getint("port",8000)
    log.info(f"Starting Shift Kiosk Server v2.0 on {host}:{port}")
    uvicorn.run("server:app", host=host, port=port, reload=False)







