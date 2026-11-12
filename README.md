# ShiftKiosk

ShiftKiosk is a two-part workforce attendance system for the **Infosys E.ON** GSD/WIC team. A fullscreen **kiosk client** (`main_kiosk.py`) runs on each agent's Windows workstation and sends shift-status events (On Shift, Sick Leave, Emergency, Off) to a central **FastAPI server** (`server.py`). The server stores events in SQL Server, broadcasts live updates over WebSocket, and serves a web dashboard at `/dashboard` that supervisors use to monitor real-time attendance, run manual check-ins/logouts, and export reports.

---

## Tech Stack

| Component | Technology | Version |
|-----------|-----------|---------|
| Server framework | FastAPI | 0.115.x (latest) |
| ASGI runner | Uvicorn | 0.30.x |
| Database driver | pyodbc | 5.x |
| Database | SQL Server Express | 2022, `localhost\SQLEXPRESS` |
| Excel read | openpyxl | 3.1.x |
| HTTP client (notifications) | httpx | optional |
| Kiosk GUI | Python tkinter | stdlib |
| Kiosk HTTP | requests | 2.x |
| Server Python | CPython 3.12, **32-bit** (`Python312-32`) | 32-bit ODBC driver requires 32-bit Python; path: `C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe` |
| Kiosk Python  | CPython 3.12, 64-bit | System-wide install at `C:\Program Files\Python312` |

**Server-side packages** (pinned in `requirements.txt`):
```
pip install fastapi uvicorn pyodbc openpyxl httpx
```
**Kiosk-side packages**: `requests` (2.34.2) only — installed **offline** from `deploy/Files/wheels` using `--no-index --find-links`. No server packages are needed on agent laptops.

---

## Installation and Running

### 1. SQL Server

Connect to `localhost\SQLEXPRESS` and create the database and required objects. The server expects:
- Database: `ShiftKioskDB` (configurable in `server_config.ini`)
- Tables: `agents`, `status_log`, `manual_actions`
- Views: `vw_current_status`, `vw_shift_summary`
- Windows Authentication (Trusted Connection)

The schema SQL is not included in this repository — contact the project owner.

### 2. Server

**Do not start `server.py` manually.** The server runs exclusively through the scheduled task `ShiftKioskServer`, which invokes `C:\HealthCheck\watchdog_shiftkiosk_server.ps1`. The watchdog starts 32-bit Python and restarts the server on exit. Starting manually leaves an orphan process holding port 8000 (three such orphans — PID 30420, 20888, 30524, all `C:\Python39\python.exe` — required manual termination on 2026-08-03).

To restart after changes to `server.py` or `server_config.ini`:
```powershell
schtasks /End /TN ShiftKioskServer
schtasks /Run /TN ShiftKioskServer
Start-Sleep -Seconds 40        # 30s watchdog startup delay + ~10s server boot
curl http://localhost:8000/health
```

Server starts on `0.0.0.0:8000`. Dashboard available at:
- Local: http://localhost:8000/dashboard
- Tunnel: https://ssr7tm2l-8000.euw.devtunnels.ms/dashboard

### 3. Kiosk Client

The kiosk runs on the agent's workstation and is started automatically by the `ShiftKiosk` scheduled task (AtLogon, PT1M delay, BUILTIN\Users principal). It reads `config.ini` to find the server URL and API key.

For local testing only (not on agent machines):
```powershell
cd C:\ShiftKiosk\kiosk
python main_kiosk.py
```

### 4. Deploy

The `deploy/` folder contains a PowerShell deployment script for pushing the kiosk to workstations:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\deploy\Deploy-Application.ps1
```

---

### 5. Agent sync (Pulse -> ShiftKioskDB)

`ShiftKioskDB.agents` is a **copy** of the Pulse employee list; nothing synchronises it
automatically. The historical sync (`C:\GSDDashboard_secure\sync_shiftkiosk_agents.ps1`)
used a hand-maintained list of 118 rows, so a new employee never reached the kiosk.

The supported sync lives here and reads Pulse **read-only**:

```powershell
python C:\ShiftKiosk_secure\scripts\sync_agents_from_pulse.py --dry-run   # plan only
python C:\ShiftKiosk_secure\scripts\sync_agents_from_pulse.py             # apply, one transaction
```

* source `GSDDashboard.dbo.Employees` (read-only) -> target `ShiftKioskDB.dbo.agents`
* an employee **without a KID** is inserted with `windows_username = employee_id`
* a kiosk row is matched by `employee_id`, then `primary_kid`, then `windows_username` - never by name
* a legacy row superseded by a current active Pulse record is left untouched
* a departed employee is deactivated (`active=0`), never deleted, so attendance history survives
* `--kiosk-from <snapshot.tsv>` plans against a snapshot instead of the live table

Offline regression (no database): `python -m unittest discover -s tests -p "test_sync_agents_plan.py"`

The kiosk server is not involved, so no server restart or deploy is required.

---
## Configuration

### Server (`server/server_config.ini`)

| Key | Default | Description |
|-----|---------|-------------|
| `[Server] host` | `0.0.0.0` | Bind address |
| `[Server] port` | `8000` | Bind port |
| `[Server] api_key` | — | Bearer key for all authenticated endpoints |
| `[Database] server` | `localhost\SQLEXPRESS` | SQL Server instance |
| `[Database] database` | `ShiftKioskDB` | Database name |
| `[Database] driver` | `ODBC Driver 17 for SQL Server` | ODBC driver name |
| `[Notifications] teams_enabled` | `False` | Send Teams adaptive cards |
| `[Notifications] teams_webhook_url` | — | Power Automate webhook URL |
| `[Notifications] email_enabled` | `False` | Send email notifications |
| `[Notifications] notify_sick_leave` | `True` | Notify on sick leave events |
| `[Notifications] notify_on_shift` | `False` | Notify on on-shift events |
| `[Email] smtp_server` | `smtp.office365.com` | SMTP host |
| `[Email] smtp_port` | `587` | SMTP port |
| `[Email] sender_email` | — | Sender address |
| `[Email] sender_password` | — | App password |
| `[Email] recipient_email` | — | Notification recipient |

### Kiosk (`kiosk/config.ini`)

| Key | Description |
|-----|-------------|
| `[Company] name` | Company name shown in the kiosk header |
| `[Server] url` | Base URL of the FastAPI server (tunnel or LAN) |
| `[Server] api_key` | Must match `server_config.ini` api_key |
| `[Security] supervisor_exit_shortcut` | Key combo to exit kiosk (default: Ctrl+Shift+Alt+A) |
| `[settings] language` | Language: `de` (German), `en` (English), or `auto` (default — detect from Windows) |

### Language Detection

Resolution order when `language = auto` (or key/section is missing):

1. Explicit `de` or `en` in `[settings] language` — always wins, no detection needed
2. Calls `GetUserDefaultUILanguage()` (Windows API, no network, no registry write)
   - Primary language ID `0x07` → `"de"` (covers de-DE, de-AT, de-CH)
   - Any other primary ID → `"en"`
3. Any exception during detection → `"en"` (never crashes the kiosk)

Server-side status codes (`ON_SHIFT`, `SICK_LEAVE`, `EMERGENCY`, `OFF`, `AUTO_LOGOUT`) are always English internal values and are never translated — only displayed text changes.

### Language Policy (permanent rule)

Every string a human can see in this product is **English or German only**, selected by the DE/EN switch:

- **Dashboard (port 8000)**: menus, titles, buttons, columns, tabs, counters, filters, dialogs, toasts, tooltips, placeholders, ARIA labels, alerts, empty states and CSV/XLSX headers.
- **Kiosk client**: every string the agent sees (buttons, status labels, confirmations, timers, reminders, error and feedback messages).
- **Not translated, never renamed**: API field names, the `agent_group` values `WIC` / `VOICE` / `VWIC` / `BO`, and the internal status codes (`ON_SHIFT`, `SICK_LEAVE`, `EMERGENCY`, `OFF`, `AUTO_LOGOUT`, `PAUSE`).

Serbian, Croatian and Bosnian must never appear on any user-visible surface, and one view must never mix languages. Instructions and operator notes may be written in Serbian — that is the language of communication, not of the application. Never copy a label from an instruction straight into the UI; translate it. The established domain names stay as they are: `WIC`, `VWIC`, `VOICE`, `BO`, `TL`, `KID`.

Implementation rules:

- All dashboard text lives in the `I18N.de` / `I18N.en` dictionaries in `server/server.py`. The static `data-i18n` default text is English and is replaced from the dictionary on load. A new key goes into **both** dictionaries — never a hard-coded literal in the HTML.
- All kiosk text lives in the `STRINGS["de"]` / `STRINGS["en"]` dictionaries in `kiosk-ng/main_kiosk.py`.
- CSV/XLSX exports take the `lang` parameter and must define both an `en` and a `de` header set.
- Administrator-only tooling (`tools/new_kiosk.ps1`, `tools/new_agent.ps1`, `tools/PILOT_STEPS.txt`, `tools/SPISAK.*`) is not user-visible and may stay in Serbian; anything shown on a kiosk screen or in the dashboard may not.

---

## Pages / Views

### `/dashboard` — Live Dashboard

The supervisor view uses the **WorkForce Pulse** web design system: a 248 px collapsible dark sidebar, compact page-aware topbar, attribution strip, and a scrollable content area with page headings, filter panels and dense tables. On smaller screens the sidebar becomes an accessible menu drawer. All eight existing views remain available, grouped into Operations, WIC Management and Administration:

#### Live / Anwesenheit (Live Attendance)
Real-time attendance table for all active agents, updated via WebSocket with a 60-second polling fallback. Shows each agent's check-in time, time on shift, check-out time, current status, and notes. Supports:
- **TL Filter** — filter by team leader
- **Status filter** — filter by attendance status
- **Agent / Agent filter** — real-time name search (new)
- **Manual check-in** — supervisor button to check in an agent who forgot
- **Manual log-off** — supervisor button to log off an active or sick agent
- **Emergency acknowledge** — acknowledge and log off an emergency alert

#### Schicht / Uebersicht (Shift Summary)
Historical daily summary per agent: start time, end time, total duration, auto-logout flag. Filterable by date.

#### Import / Admin
Upload a WIC Shift Plan Excel file (`.xlsx`) to bulk-import or update agent records. Supported columns: `Emp ID`, `Employee Name`, `Team Leader`, `WIC Location`, `Engagement`, `Windows Username`. Also shows the full agent list with TL filter and inactive toggle.

#### Audit / Protokoll (Audit Log)
Read-only log of all manual actions (supervisor check-ins, logouts, emergency acknowledgements) with timestamp, agent name, action type, and who performed it.

#### WIC Coverage
Date and WIC-center selection, per-agent check-in/check-out and coverage, with Excel export.

#### WIC Agents
Searchable MAIN, BACKUP and REGIONAL assignments, opening hours, presence indicators and keyboard-accessible agent-detail popovers.

#### WIC Attendance
Date-range and center filters, agent/center grouping, worked and pause durations, CSV and XLSX exports.

#### Hours Report
Date-range and TL filters, days worked, total/average hours and auto-logouts. The separate Logout Audit section retains SELF/MANUAL/AUTO/OPEN filters, clickable KPIs, threshold/invalid markers and CSV/XLSX exports.

Manual check-in location selection, check-in/logout/emergency confirmations and WIC-center editing use themed dialogs with keyboard focus management and Escape/cancel support. Import/Admin includes `.xlsx` upload, the existing template download and per-import results; import and all administrative actions still use the existing authenticated endpoints.

---

## Status Types

| Internal Value | Attendance Status | Display Label | Meaning |
|----------------|------------------|---------------|---------|
| `ON_SHIFT` | `ACTIVE` | Active / Aktiv | Agent checked in and working |
| `SICK_LEAVE` | `SICK` | Sick Leave / Krankmeldung | Agent reported sick |
| `OFF` | `DONE` | Off / Abwesend | Agent checked out normally |
| `AUTO_LOGOUT` | `DONE` | Off / Abwesend | Session auto-ended after 9h |
| `EMERGENCY` | `EMERGENCY` | Emergency / Notfall | Agent pressed emergency button |
| *(none today)* | `NOT_CHECKED_IN` | Not Checked In / Nicht eingecheckt | No event received today |

---

## Filter Options (Live Attendance Tab)

| Filter | How it works |
|--------|-------------|
| **TL Filter / TL Filter** | Exact match on `team_leader` field; populated from DB |
| **Status** | Exact match on `attendance_status` (ACTIVE, SICK, DONE, EMERGENCY, NOT_CHECKED_IN, AUTO_LOGOUT) |
| **Agent / Agent** | Case-insensitive substring match on `full_name`; real-time as you type |
| Counter tiles | Click any counter tile to quick-set the status filter |

All three filters stack (AND logic). Clear the field to remove a filter.

---

## Theme

The dashboard supports **dark mode** (default) and **light mode** through the Hell/Light and Dunkel/Dark segmented controls in the topbar. The choice is saved as `kiosk_theme`; DE/EN is saved as `dash_lang`, and desktop sidebar collapse as `kiosk_sidebar_collapsed`.

The sidebar uses independent dark `--nav-*` tokens in both content themes. Space-separated RGB tokens, Segoe UI Variable Text/Segoe UI, Cascadia Mono, neutral primary actions, 12 px table data and large KPI values follow the current WorkForce Pulse system. The bright `--signal-live` heartbeat remains separate from semantic good/covered colors. Live status cards appear on Live; logout-audit cards appear in Hours Report. Emergency/reconnect banners remain visible across views. Reduced-motion preferences are respected.

Everything remains embedded in `DASHBOARD_HTML` in `server/server.py`: no React build, external assets, or runtime dependency on the reference `C:\GSDDashboard` checkout. The web redesign does not change the desktop kiosk, database/API, installers or deployment configuration.

### Offline dashboard checks

`python scripts\validate_dashboard.py` parses Python without importing the server (and therefore without `db_init()`), checks unique dashboard IDs and uses `node --check` on the **evaluated** embedded JavaScript.

For browser regression, use an installed Playwright package and Microsoft Edge:

```powershell
python scripts\validate_dashboard.py --output "$env:TEMP\shiftkiosk-ui-check"
# If Playwright is installed outside this checkout, set NODE_PATH to that installation's node_modules.
node scripts\test_dashboard.cjs "$env:TEMP\shiftkiosk-ui-check"
```

The browser script intercepts every HTTP request and replaces WebSocket traffic with local fixtures. It checks all eight views in DE/EN, both themes, desktop/mobile, keyboard navigation, dialogs, manual/admin/import actions, exports and reconnect behavior. Screenshots are written only to the supplied output directory. It never starts `server.py`, connects to SQL or changes real attendance data.

Source changes become live only after the authorized `ShiftKioskServer` scheduled-task restart described above; an offline preview is not a deployment.

---

## Security

The dashboard obtains a short-lived session token on page load from `GET /api/session`. All subsequent API calls use this token — the master API key is never sent to the browser. Tokens are HMAC-SHA256-signed with the master key and expire after 8 hours. Kiosk clients continue to authenticate with the master key via the `X-API-Key` header.

The server is intended for internal network / dev-tunnel use. Do not expose it publicly without adding a login layer in front of `/api/session`.

**Note:** The `api_key` value was committed to the repository in three early commits (`0717d87`, `560ba47`, `77304d3`) and remains in git history; the repository must stay **private**.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Bash / Git fail: `dofork: child died unexpectedly, exit code 0xC0000142` | Mandatory ASLR (`ForceRelocateImages`) enforced by Intune/GPO breaks Cygwin `fork()` | Run `C:\ShiftKiosk\fix_bash_aslr.ps1` as Administrator. May recur after Intune policy sync — rerun the script. |
| Dashboard shows 0 rows in Live tab | SQL error in `db_get_attendance()` — column missing in `status_log` | Restart server — `db_init()` adds missing columns on startup |
| `POST /api/status` returns 401 | API key mismatch between `kiosk/config.ini` and `server_config.ini` | Synchronise both keys |
| Kiosk queues all events, never sends | Tunnel down or URL changed | Check `ShiftKioskTunnel` task; verify `[Server] url` in `kiosk/config.ini` |
| Agent not appearing on dashboard | `windows_username` in `agents` table does not match Windows login | `UPDATE agents SET windows_username=? WHERE id=?` |
| Kiosk shows wrong language or `[key]` placeholders | `[settings]` section absent from `config.ini` after re-deploy | Ensure `config.ini` contains `[settings]` with `language = auto` |
| Kiosk not starting at logon on agent machine | `\ShiftKiosk` task not registered or Python path wrong | Run `deploy\install_kiosk.bat` as Administrator on the agent machine |
