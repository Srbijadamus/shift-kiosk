# server.py — Shift Kiosk FastAPI Server
# Language: English / German | Version: 2.0.0

import asyncio, configparser, csv, io, logging, openpyxl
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
            if isinstance(v, (datetime, __import__('datetime').date)): d[k] = str(v)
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
    q = """SELECT a.id AS agent_id, a.full_name, a.team_leader, a.windows_username,
           a.employee_id, a.location,
           CAST(GETDATE() AS DATE) AS work_date,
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
             SELECT agent_username, status, agent_timestamp, note,
                    emergency_acked, emergency_acked_by, id,
                    ROW_NUMBER() OVER (PARTITION BY agent_username ORDER BY server_received DESC) AS rn
             FROM status_log
             WHERE CAST(agent_timestamp AS DATE) = CAST(GETDATE() AS DATE)
           ) sl ON a.windows_username=sl.agent_username AND sl.rn=1
           LEFT JOIN (
             SELECT agent_username, MIN(agent_timestamp) AS agent_timestamp
             FROM status_log WHERE status='ON_SHIFT'
             AND CAST(agent_timestamp AS DATE)=CAST(GETDATE() AS DATE)
             GROUP BY agent_username
           ) first_on ON a.windows_username=first_on.agent_username
           LEFT JOIN (
             SELECT agent_username, MAX(agent_timestamp) AS agent_timestamp
             FROM status_log WHERE status IN ('OFF','AUTO_LOGOUT')
             AND CAST(agent_timestamp AS DATE)=CAST(GETDATE() AS DATE)
             GROUP BY agent_username
           ) last_off ON a.windows_username=last_off.agent_username
           LEFT JOIN (
             SELECT agent_username, MAX(agent_timestamp) AS agent_timestamp
             FROM status_log WHERE status='ON_SHIFT'
             AND CAST(agent_timestamp AS DATE)=CAST(GETDATE() AS DATE)
             GROUP BY agent_username
           ) last_on ON a.windows_username=last_on.agent_username
           WHERE a.active=1"""
    p = []
    if filter_tl: q += " AND a.team_leader=?"; p.append(filter_tl)
    q += " ORDER BY CASE WHEN first_on.agent_timestamp IS NULL THEN 0 ELSE 1 END, a.full_name"
    cur.execute(q, *p); rows = _rows(cur); conn.close(); return rows

def db_get_teams() -> list:
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT DISTINCT team_leader FROM agents WHERE active=1 ORDER BY team_leader")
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
                for val in [emp_id, loc, eng, win_usr]:
                    if val in ('#N/A','N/A','None','nan',''): val = ''
                if loc in ('#N/A','N/A','None','nan'): loc = ''
                if emp_id in ('#N/A','N/A','None','nan'): emp_id = ''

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

# ---------------------------------------------------------------------------
# FastAPI
# ---------------------------------------------------------------------------
app = FastAPI(title="Shift Kiosk Server", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

async def verify_api_key(x_api_key: Optional[str] = Header(None)):
    if not x_api_key or x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")

class StatusPayload(BaseModel):
    agent_username: str; agent_hostname: str; status: str
    note: str = ""; timestamp: str; client_version: str = "2.0.0"

class ManualActionPayload(BaseModel):
    agent_id: int; performed_by: str; note: str = ""

class AckPayload(BaseModel):
    acked_by: str

VALID_STATUSES = {"ON_SHIFT","SICK_LEAVE","OFF","EMERGENCY","AUTO_LOGOUT"}

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/health")
async def health():
    return {"status":"ok","server_time":datetime.now().isoformat()}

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
    return db_get_attendance(date, tl)

@app.post("/api/manual-checkin", dependencies=[Depends(verify_api_key)])
async def manual_checkin(payload: ManualActionPayload):
    conn = get_conn(); cur = conn.cursor()
    cur.execute("SELECT full_name, windows_username, team_leader FROM agents WHERE id=? AND active=1", payload.agent_id)
    agent = cur.fetchone()
    if not agent: raise HTTPException(404, "Agent not found")
    full_name, win_usr, tl = agent
    note = f"Manual check-in by {payload.performed_by} / Manuell durch {payload.performed_by}"
    cur.execute("""INSERT INTO status_log (agent_username,agent_hostname,status,note,agent_timestamp,agent_id)
                   VALUES (?,?,?,?,GETDATE(),?)""", win_usr or full_name, 'MANUAL', 'ON_SHIFT', note, payload.agent_id)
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
                   VALUES (?,?,?,?,DATEADD(hour,2,GETDATE()),?)""", win_usr or full_name, 'MANUAL', 'OFF', note, payload.agent_id)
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
    except Exception as e: log.error(f"WS init: {e}")
    async def keepalive():
        while True:
            await asyncio.sleep(30)
            try: await ws.send_json({"type":"ping"})
            except: break
    ping = asyncio.create_task(keepalive())
    try:
        while True: await ws.receive_text()
    except WebSocketDisconnect: pass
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
</style>
</head>
<body>
<header>
  <h1>&#128202; Shift Kiosk Dashboard &mdash; Infosys E.ON</h1>
  <div class="header-right">
    <button class="mute-btn" id="muteBtn" onclick="toggleMute()">Mute / Ton aus</button>
    <button class="icon-btn" onclick="refreshData()">&#8635; Refresh</button>
    <span id="clock"></span>
  </div>
</header>
<div id="emerg-banner" onclick="switchTab('live')">&#128680; EMERGENCY / NOTFALL &mdash; click to view / klicken zum Anzeigen</div>
<div id="reconnect-banner">&#9888; Connection lost / Verbindung getrennt &mdash; reconnecting...</div>
<div class="counters">
  <div class="counter c-on" onclick="filterByStatus('ACTIVE')">On Shift / Im Dienst<br><span id="cnt-on">0</span></div>
  <div class="counter c-sick" onclick="filterByStatus('SICK')">Sick / Krank<br><span id="cnt-sick">0</span></div>
  <div class="counter c-off" onclick="filterByStatus('DONE')">Done / Fertig<br><span id="cnt-off">0</span></div>
  <div class="counter c-emerg" onclick="filterByStatus('EMERGENCY')">Emergency / Notfall<br><span id="cnt-emerg">0</span></div>
  <div class="counter c-notchecked" onclick="filterByStatus('NOT_CHECKED_IN')">Not checked in / Nicht eingecheckt<br><span id="cnt-notchecked">0</span></div>
</div>
<div class="tabs">
  <div class="tab active" onclick="switchTab('live')">&#128994; Live Attendance</div>
  <div class="tab" onclick="switchTab('summary')">&#128337; Shift Summary</div>
  <div class="tab" onclick="switchTab('import')">&#128228; Import / Admin</div>
  <div class="tab" onclick="switchTab('audit')">&#128203; Audit Log</div>
</div>

<!-- LIVE TAB -->
<div id="tab-live" class="tab-content active">
  <div class="toolbar">
    <label>TL Filter: <select id="tlFilter" onchange="applyTLFilter(this.value)">
      <option value="">All Teams / Alle Teams</option>
    </select></label>
    <label>Status: <select id="statusFilter" onchange="applyStatusFilter(this.value)">
      <option value="">All / Alle</option>
      <option value="NOT_CHECKED_IN">Not Checked In</option>
      <option value="ACTIVE">Active / Aktiv</option>
      <option value="SICK">Sick / Krank</option>
      <option value="DONE">Done / Fertig</option>
      <option value="EMERGENCY">Emergency</option>
      <option value="AUTO_LOGOUT">Auto Logout</option>
    </select></label>
    <label>Performed by / Durchgefuehrt von:
      <input class="performed-by-input" id="performedBy" placeholder="Your name / Ihr Name" value="Supervisor">
    </label>
    <button onclick="exportAttendanceCSV()">&#128229; Export CSV</button>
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
    <th>Start</th><th>End / Ende</th><th>Duration / Dauer</th><th>Auto Logout</th>
  </tr></thead><tbody id="summaryBody"></tbody></table>
</div>

<!-- IMPORT TAB -->
<div id="tab-import" class="tab-content">
  <div class="import-box">
    <h3>&#128228; Import Agents / Agenten importieren</h3>
    <p style="color:#8B949E;margin-bottom:12px;font-size:.85rem">
      Upload WIC_Shift_Plan.xlsx or Shift_Plan_2026.xlsx<br>
      Supported columns: Emp ID, Employee Name, Team Leader, WIC Location, Engagement
    </p>
    <input type="file" id="importFile" accept=".xlsx">
    <div style="display:flex;gap:8px;margin-top:10px">
      <button onclick="uploadAgents()" class="btn-primary toolbar button">&#11014; Upload &amp; Import</button>
      <a href="/api/agents-template" style="text-decoration:none">
        <button class="toolbar button">&#128229; Download Template</button>
      </a>
    </div>
    <div id="importResult" class="result-box" style="display:none"></div>
  </div>
  <div class="section-title">Agent List / Agentenliste</div>
  <div class="toolbar">
    <label>TL: <select id="agentTLFilter" onchange="loadAgentList()">
      <option value="">All / Alle</option>
    </select></label>
    <label><input type="checkbox" id="showInactive" onchange="loadAgentList()"> Show inactive / Inaktive zeigen</label>
    <button onclick="exportAgentsCSV()">&#128229; Export CSV</button>
  </div>
  <table><thead><tr>
    <th>Full Name</th><th>Team Leader</th><th>Employee ID</th>
    <th>Windows Username</th><th>Location</th><th>Active</th>
  </tr></thead><tbody id="agentListBody"></tbody></table>
</div>

<!-- AUDIT TAB -->
<div id="tab-audit" class="tab-content">
  <div class="toolbar">
    <button onclick="loadAuditLog()">&#8635; Refresh</button>
  </div>
  <table><thead><tr>
    <th>Time / Zeit</th><th>Agent</th><th>Action</th><th>Performed By</th><th>Note</th>
  </tr></thead><tbody id="auditBody"></tbody></table>
</div>

<script>
let muted=false, liveMode=true, ws, audioCtx;
let allAgents=[], currentTLFilter='', currentStatusFilter='';
const API_KEY = 'FbHCS6VuEflvTKCgLUvvf-eEyJKxgnbd3McQzq4l0PM';
const HEADERS = {'Content-Type':'application/json','X-API-Key':API_KEY};

function toggleMute(){muted=!muted;document.getElementById('muteBtn').textContent=muted?'Unmute / Ton an':'Mute / Ton aus';}
function playAlert(){if(muted)return;try{if(!audioCtx)audioCtx=new(window.AudioContext||window.webkitAudioContext)();const o=audioCtx.createOscillator(),g=audioCtx.createGain();o.connect(g);g.connect(audioCtx.destination);o.frequency.value=880;g.gain.setValueAtTime(.4,audioCtx.currentTime);g.gain.exponentialRampToValueAtTime(.001,audioCtx.currentTime+1.2);o.start();o.stop(audioCtx.currentTime+1.2);}catch(e){}}
function updateClock(){document.getElementById('clock').textContent=new Date().toLocaleString('de-DE');}
setInterval(updateClock,1000);updateClock();

function switchTab(name){
  ['live','summary','import','audit'].forEach((t,i)=>{
    document.querySelectorAll('.tab')[i].classList.toggle('active',t===name);
    document.getElementById('tab-'+t).classList.toggle('active',t===name);
  });
  if(name==='summary')loadSummary();
  if(name==='import'){loadAgentList();loadTeamDropdowns();}
  if(name==='audit')loadAuditLog();
}

const STATUS_LABELS={
  NOT_CHECKED_IN:'Not Checked In / Nicht eingecheckt',
  ACTIVE:'Active / Aktiv',DONE:'Done / Fertig',
  SICK:'Sick Leave / Krankmeldung',
  EMERGENCY:'Emergency / Notfall',AUTO_LOGOUT:'Auto Logout'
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

function renderLive(agents){
  allAgents=agents;
  let filtered=agents;
  if(currentTLFilter)filtered=filtered.filter(a=>a.team_leader===currentTLFilter);
  if(currentStatusFilter)filtered=filtered.filter(a=>a.attendance_status===currentStatusFilter);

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
      (a.attendance_status==='ACTIVE'?'<em style="color:#8B949E">Active</em>':'--');

    let onShift='--';
    if(a.attendance_status==='ACTIVE'&&a.checkin_time){
      const mins=(Date.now()-new Date(a.checkin_time).getTime())/60000;
      onShift=elapsedHHMM(a.checkin_time)+(mins>480?' <span class="warn-icon">&#9888; 8h+</span>':'');
    }else if(a.attendance_status==='DONE'&&a.minutes_on_shift!=null){
      onShift=Math.floor(a.minutes_on_shift/60)+'h '+(a.minutes_on_shift%60)+'m';
    }

    // Action buttons
    let actions='';
    const pb=`document.getElementById('performedBy').value||'Supervisor'`;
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
  if(!confirm('Check in this agent? Performed by: '+pb))return;
  const r=await fetch('/api/manual-checkin',{method:'POST',headers:HEADERS,body:JSON.stringify({agent_id:agentId,performed_by:pb})});
  if(!r.ok)alert('Error: '+await r.text());
  else{setTimeout(refreshData,500);}
}

async function manualLogout(agentId){
  const pb=document.getElementById('performedBy').value||'Supervisor';
  if(!confirm('Log off this agent? Performed by: '+pb))return;
  const r=await fetch('/api/manual-logout',{method:'POST',headers:HEADERS,body:JSON.stringify({agent_id:agentId,performed_by:pb})});
  if(!r.ok)alert('Error: '+await r.text());
  else{setTimeout(refreshData,500);}
}

async function ackEmergency(statusLogId){
  const pb=document.getElementById('performedBy').value||'Supervisor';
  if(!confirm('ACKNOWLEDGE EMERGENCY? Performed by: '+pb))return;
  const r=await fetch('/api/emergency/ack/'+statusLogId,{method:'POST',headers:HEADERS,body:JSON.stringify({acked_by:pb})});
  if(!r.ok)alert('Error: '+await r.text());
}

function renderSummary(rows){
  const body=document.getElementById('summaryBody');body.innerHTML='';
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    if(r.was_auto_logout)tr.style.background='#FF174410';
    const dur=r.duration_minutes!=null?Math.floor(r.duration_minutes/60)+'h '+(r.duration_minutes%60)+'m':'<em>Active</em>';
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
  const r=await fetch('/api/summary?'+(d?'date='+d:''),{headers:{'X-API-Key':API_KEY}});
  renderSummary(await r.json());
}

async function loadAgentList(){
  const tl=document.getElementById('agentTLFilter').value;
  const inactive=document.getElementById('showInactive').checked;
  let url='/api/agents?';
  if(tl)url+='tl='+encodeURIComponent(tl)+'&';
  if(inactive)url+='active=false';
  const r=await fetch(url,{headers:{'X-API-Key':API_KEY}});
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
  const r=await fetch('/api/teams',{headers:{'X-API-Key':API_KEY}});
  const teams=await r.json();
  ['tlFilter','agentTLFilter'].forEach(id=>{
    const sel=document.getElementById(id);
    while(sel.options.length>1)sel.remove(1);
    teams.forEach(t=>{const o=document.createElement('option');o.value=t;o.text=t;sel.appendChild(o);});
  });
}

async function loadAuditLog(){
  const r=await fetch('/api/audit-log',{headers:{'X-API-Key':API_KEY}});
  const rows=await r.json();
  const body=document.getElementById('auditBody');body.innerHTML='';
  rows.forEach(row=>{
    const tr=document.createElement('tr');
    tr.innerHTML='<td>'+(row.performed_at?new Date(row.performed_at).toLocaleString('de-DE'):'')+'</td>'+
      '<td>'+row.agent_full_name+'</td><td>'+row.action+'</td><td>'+row.performed_by+'</td><td>'+row.note+'</td>';
    body.appendChild(tr);
  });
}

async function uploadAgents(){
  const file=document.getElementById('importFile').files[0];
  if(!file){alert('Please select a file / Datei auswaehlen');return;}
  const fd=new FormData();fd.append('file',file);
  const res=document.getElementById('importResult');
  res.style.display='block';res.innerHTML='Uploading / Hochladen...';
  try{
    const r=await fetch('/api/import-agents',{method:'POST',headers:{'X-API-Key':API_KEY},body:fd});
    const d=await r.json();
    res.innerHTML='<b style="color:#00C851">Import complete / Import abgeschlossen</b><br>'+
      'Inserted / Neu: '+d.inserted+' | Updated / Aktualisiert: '+d.updated+' | Skipped / Uebersprungen: '+d.skipped+
      (d.errors.length?'<div class="err-list"><b>Errors:</b><br>'+d.errors.join('<br>')+'</div>':'');
    loadAgentList();loadTeamDropdowns();
  }catch(e){res.innerHTML='<span style="color:#FF1744">Error: '+e+'</span>';}
}

function exportAttendanceCSV(){
  window.open('/api/export/attendance/csv?'+(currentTLFilter?'tl='+encodeURIComponent(currentTLFilter):''),'_blank');
}
function exportSummaryCSV(){
  const d=document.getElementById('summaryDate').value;
  window.open('/api/export/summary/csv?'+(d?'date='+d:''),'_blank');
}
function exportAgentsCSV(){
  const tl=document.getElementById('agentTLFilter').value;
  window.open('/api/agents?'+(tl?'tl='+encodeURIComponent(tl):''),'_blank');
}

function showLive(){liveMode=true;renderLive(allAgents);}

function refreshData(){
  fetch('/api/attendance',{headers:{'X-API-Key':API_KEY}}).then(r=>r.json()).then(d=>{
    renderLive(d);updateCounters(d);
  });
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

// Init
fetch('/api/attendance',{headers:{'X-API-Key':'FbHCS6VuEflvTKCgLUvvf-eEyJKxgnbd3McQzq4l0PM'}}).then(r=>r.json()).then(d=>{allAgents=d;renderLive(d);updateCounters(d);});fetch('/api/teams',{headers:{'X-API-Key':'FbHCS6VuEflvTKCgLUvvf-eEyJKxgnbd3McQzq4l0PM'}}).then(r=>r.json()).then(ts=>{['tlFilter','agentTLFilter'].forEach(id=>{const s=document.getElementById(id);ts.forEach(t=>{const o=document.createElement('option');o.value=t;o.text=t;s.appendChild(o);});});});connectWS();
loadTeamDropdowns();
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







