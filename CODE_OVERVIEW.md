# Code Overview

## `server/server.py`

**Purpose:** FastAPI application that is the central hub of the system. Receives status events from kiosk clients, stores them in SQL Server, broadcasts live updates via WebSocket, and serves the supervisor dashboard as embedded HTML at `/dashboard`.

**Key functions/classes exported (by section):**

| Symbol | Type | Description |
|--------|------|-------------|
| `get_conn()` | function | Opens a pyodbc connection to SQL Server, trying ODBC 18, 17, and the configured driver in order |
| `_rows(cur)` | function | Converts a pyodbc cursor result set to a list of dicts with datetime values serialized to strings |
| `db_insert_status(payload, ip)` | function | Inserts one status event into `status_log`, resolves `agent_id` from `agents` table, returns the new row ID |
| `db_update_notification(row_id, ...)` | function | Sets `teams_sent`/`email_sent` flags after notification delivery |
| `db_get_current_status()` | function | Returns all rows from `vw_current_status` |
| `db_get_history(date, status)` | function | Queries `status_log` with optional date and status filters |
| `db_get_stats()` | function | Returns a `{status: count}` dict from `vw_current_status` |
| `db_get_shift_summary(date)` | function | Returns rows from `vw_shift_summary` for a given date (today if None) |
| `db_get_attendance(date, tl)` | function | Large JOIN query that returns the live attendance view for all active agents; `date` parameter correctly filters all five subquery date comparisons via parameterized SQL |
| `db_get_teams()` | function | Returns distinct `team_leader` values from `agents` |
| `db_get_agents(tl, active_only)` | function | Returns agent records with optional TL and active-only filters |
| `db_get_audit_log()` | function | Returns all `manual_actions` joined with `agents.full_name` |
| `import_agents_from_excel(bytes)` | function | Parses one or more sheets from an `.xlsx` file, upserts agent records into the `agents` table, returns `{inserted, updated, skipped, errors}` |
| `send_teams(payload, subject)` | async function | Posts an Adaptive Card to the configured Teams webhook; returns True on success |
| `send_email(payload, subject)` | async function | Sends an HTML notification email via SMTP/TLS; returns True on success |
| `should_notify(status)` | function | Returns True if a notification should fire for the given status, based on config flags |
| `get_agent_info(username)` | function | Looks up `full_name` and `team_leader` for a Windows username |
| `ConnectionManager` | class | Manages the list of active WebSocket connections; provides `connect`, `disconnect`, `broadcast` |
| `_issue_session_token()` | function | Generates an HMAC-SHA256-signed `{timestamp}.{signature}` token valid for 8 hours |
| `_verify_session_token(token)` | function | Validates a session token: checks TTL and HMAC signature |
| `db_init()` | function | Creates `wic_centers` table if it doesn't exist; called once at module load |
| `db_get_wic_centers()` | function | Returns all active WIC centers |
| `db_get_wic_coverage(date, wic_id)` | function | Returns all agents with checkin/checkout for `date` and per-agent `covered` bool; returns `None` if WIC center not found |
| `manager` | instance | Singleton `ConnectionManager` used by all endpoints |
| `app` | FastAPI instance | The main application object with CORS middleware and all routes |
| `DASHBOARD_HTML` | string | Self-contained WorkForce Pulse-style HTML/CSS/JS supervisor dashboard served at `/dashboard`; eight views, no frontend build or reference-checkout runtime dependency |

**API routes registered:**

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/health` | None | Liveness check |
| GET | `/api/session` | None | Issues a short-lived HMAC session token for dashboard use |
| POST | `/api/status` | API key | Receive status event from kiosk client |
| POST | `/api/import-agents` | API key | Upload `.xlsx` to bulk-upsert agents |
| GET | `/api/agents` | None | List agents (optional TL + active filter) |
| GET | `/api/teams` | None | List distinct team leaders |
| GET | `/api/attendance` | None | Live attendance for all agents |
| POST | `/api/manual-checkin` | API key | Supervisor check-in for an agent |
| POST | `/api/manual-logout` | API key | Supervisor log-off for an agent |
| POST | `/api/emergency/ack/{id}` | API key | Acknowledge emergency and log off |
| GET | `/api/audit-log` | API key | Full audit trail of manual actions |
| GET | `/api/history` | API key | Raw `status_log` with date/status filter |
| GET | `/api/stats` | API key | Status counts from current view |
| GET | `/api/summary` | API key | Shift summary from `vw_shift_summary` |
| GET | `/api/export/csv` | API key | Download `status_log` as CSV |
| GET | `/api/export/attendance/csv` | API key / token | Download today's attendance as CSV |
| GET | `/api/export/summary/csv` | API key / token | Download shift summary as CSV with bilingual headers |
| GET | `/api/agents/export/csv` | API key / token | Download agent list as CSV with bilingual headers |
| GET | `/api/wic-centers` | API key / token | List all active WIC centers |
| POST | `/api/wic-centers` | API key / token | Create a new WIC center |
| PUT | `/api/wic-centers/{id}` | API key / token | Update a WIC center |
| DELETE | `/api/wic-centers/{id}` | API key / token | Soft-delete a WIC center (active=0) |
| GET | `/api/wic-coverage` | API key / token | Get per-agent coverage report for a date + WIC center |
| GET | `/api/wic-coverage/export/xlsx` | API key / token | Download WIC coverage as colour-coded Excel file |
| GET | `/api/agents-template` | None | Download blank agent import template |
| WS | `/ws` | None | WebSocket for live dashboard push |
| GET | `/dashboard` | None | Serve the supervisor HTML dashboard |

---

### Dashboard presentation and verification

The embedded UI uses the current Pulse RGB tokens, an independent dark navigation sidebar (248/64 px), a 56 px topbar, attribution strip and responsive scrollable page shell. `initShell()` mounts existing navigation controls into Operations/WIC/Administration groups without changing their IDs; `switchTab()` selects by ID rather than DOM order. Live counters, Hours Report logout KPIs, filter panels, tables, badges and dialogs share the token system.

`setMobileNav()` handles the small-screen drawer and background focus isolation. `confirmAction()` and `showLocationModal()` use native themed dialogs; WIC-center editing uses `dialog#wicForm`. `importAgents()` posts multipart `.xlsx` data to the existing import route. Language/theme storage, WebSocket/polling, token refresh and existing report/export/action endpoints are retained.

`scripts/validate_dashboard.py` extracts the evaluated string using Python AST (never imports the server) and checks JavaScript syntax and HTML IDs. `scripts/test_dashboard.cjs` runs an offline Playwright/Edge regression with intercepted HTTP/WebSocket fixtures and screenshot output; see README for invocation. No production server restart is part of either check.

---

## `kiosk/main_kiosk.py`

**Purpose:** Windows desktop kiosk application (tkinter) that runs on agent workstations. Presents a fullscreen status-selection screen at shift start (Phase 1), then shrinks to a floating widget after the agent checks in (Phase 2). Sends status events to the FastAPI server, queues them locally if offline, and retries in the background.

**Key symbols:**

| Symbol | Type | Description |
|--------|------|-------------|
| `log(msg)` | function | Appends a timestamped line to `kiosk.log` and stdout |
| `queue_load()` | function | Reads the JSON offline queue from `pending_queue.json` |
| `queue_save(items)` | function | Writes the offline queue back to disk |
| `queue_add(payload)` | function | Thread-safely adds a payload to the offline queue |
| `queue_flush()` | function | Attempts to resend all queued payloads; removes successfully sent ones |
| `http_post(payload)` | function | POSTs one status payload to `/api/status`; returns `(ok, error_str)` |
| `http_health()` | function | GETs `/health` to check server reachability |
| `send_status(status, note)` | function | High-level: tries to POST, falls back to queue if offline |
| `STRINGS` | dict | Nested `{"de": {key: text}, "en": {key: text}}` — every visible kiosk string; all UI text is rendered via `t()`, never hardcoded inline |
| `get_lang()` | function | Returns active language (`"de"` or `"en"`). Order: explicit override in `config.ini [settings] language` → `GetUserDefaultUILanguage()` Windows API (primary ID `0x07` = German, else English) → `"en"` on any exception |
| `t(key)` | function | Looks up `key` in `STRINGS[get_lang()]`; returns `[key]` sentinel if missing |
| `_install_key_hook()` | function | Installs a Windows low-level keyboard hook to block Win key, Alt+F4, Alt+Tab during Phase 1 |
| `_unhook()` | function | Disables key blocking and removes the hook |
| `lock_workstation()` | function | Calls `LockWorkStation()` via ctypes |
| `logoff_windows()` | function | Calls `shutdown.exe /l` to log the Windows session off |
| `_cancel_auto_timer()` | function | Cancels the 9-hour auto-logout countdown timer |
| `_start_auto_timer(callback)` | function | Starts a 9-hour daemon `threading.Timer`; triggers `callback` |
| `Phase1Kiosk` | class | Fullscreen tkinter window shown at startup. Three buttons: ON SHIFT, SICK LEAVE, EMERGENCY. Dismisses itself after ON SHIFT and calls `on_shift_callback`. Shows 30-second countdown overlay if 9h elapses. |
| `Phase2Widget` | class | Small draggable floating window (520×80) with three buttons: SICK LEAVE, EMERGENCY, OFF. Click the clock area to collapse/expand buttons. 9-hour auto-logout with fullscreen countdown. |
| `start_phase2()` | function | Instantiates and runs `Phase2Widget`; used as `Phase1Kiosk.on_shift_callback` |

**Entry point:** `if __name__ == "__main__"`: creates a mutex to prevent multiple instances, then runs `Phase1Kiosk(on_shift_callback=start_phase2).run()`.

---

## Identity rule

No agent's shift status may be reported, checked out, or acknowledged under another person's name: for NG kiosks the identity is read from the Windows session by the SYSTEM-owned broker (never from the UI) and the server additionally rejects a device's claim for any username not on record for that specific computer (`sec_user_hosts`); manual dashboard actions remain attributed to the authenticated supervisor session once accounts are provisioned, never to a client-supplied name alone.

---

## `server/server_config.ini`

**Purpose:** Configuration file for the server. Sections: `[Server]`, `[Database]`, `[Notifications]`, `[Email]`. Read once at startup by `configparser`. Not committed to git (in `.gitignore`).

---

## `kiosk/config.ini`

**Purpose:** Configuration file for the kiosk client. Sections: `[Company]`, `[Server]`, `[Security]`. Read once at startup by `configparser`.

---

## `deploy/Deploy-Application.ps1`

**Purpose:** PowerShell deployment script that pushes the kiosk client to agent workstations. Locates a Python installation with tkinter, copies `main_kiosk.py` and `config.ini`, and sets up autostart.

---

## `fix.py` (root)

**Purpose:** One-off script used during development to patch `Deploy-Application.ps1` (added a `Test-Tkinter` function and reordered Python path lookup). Already applied; safe to ignore.

---

## `kiosk/pending_queue.json`

**Purpose:** Offline queue. Holds status payloads that could not be sent because the server was unreachable. Automatically drained by the background retry thread when connectivity is restored. Excluded from git.

---

## `kiosk/kiosk.log` / `server/server.log`

**Purpose:** Rolling plain-text log files. The kiosk logs all status sends, queue operations, and errors. The server logs all received events, imports, manual actions, and WebSocket connections. Both are excluded from git.
