# Changelog

## 2026-07-15 (sessions 10–12 — Dual-language auto-detect, portability, ASLR fix, agent installer)

### Changed

- **Dual-language system** (`kiosk/main_kiosk.py`)
  - All kiosk UI strings moved into a `STRINGS` dict with `"de"` and `"en"` sub-dicts. Every visible text in Phase 1 and Phase 2 is rendered via `t(key)` — zero hardcoded strings in the UI layer.
  - `AUTO_LOGOUT` note changed to single-language English: `"Auto-logout: agent did not sign out"` (was mixed DE+EN).
  - Server-side status codes (`ON_SHIFT`, `SICK_LEAVE`, `EMERGENCY`, `OFF`, `AUTO_LOGOUT`) remain English-only internal values and are never translated.

- **`get_lang()` — auto-detect from Windows UI language** (`kiosk/main_kiosk.py`)
  - Previous behaviour: read `[settings] language` from `config.ini`, fallback `"de"`.
  - New behaviour: explicit `de`/`en` in config wins; `auto` (or missing key/section) calls `GetUserDefaultUILanguage()` Windows API; primary language ID `0x07` → `"de"` (all German variants), everything else → `"en"`; any exception → `"en"`. Never raises to caller.
  - `config.ini [settings] language` changed from `de` to `auto` in both `kiosk/` and `deploy/`.

- **`BASE_DIR` portability** (`kiosk/main_kiosk.py`)
  - Was: `Path("C:/ShiftKiosk/kiosk")` — hardcoded, broke when script was run from any other location.
  - Now: `Path(__file__).resolve().parent` — `config.ini`, `pending_queue.json`, and `kiosk.log` always resolve relative to the script's own folder, regardless of deployment path.

### Added

- **`deploy/install_kiosk.bat`** — agent installer for MWP devices (run as Administrator)
  - [1/5] Checks `py -3.12 --version`; prints clear instructions and exits if missing.
  - [2/5] Runs `install_requirements.bat` if present alongside the bat, otherwise `pip install requests`.
  - [3/5] Creates `C:\ShiftKiosk\kiosk\` if absent.
  - [4/5] Copies `main_kiosk.py` and `config.ini` from the bat's own folder (`%~dp0`) — always overwrites (`/Y`).
  - [5/5] Resolves `python.exe` via `py -3.12`, derives `TCL_LIBRARY`/`TK_LIBRARY` from same install, registers `\ShiftKiosk` task via PowerShell: principal `BUILTIN\Users` (`S-1-5-32-545`), RunLevel Highest, AtLogon with 60-second delay, `cmd.exe` wrapper to set TCL/TK env vars.
  - Idempotent (safe to run twice). Does **not** register `\ShiftKioskServer` or `\ShiftKioskTunnel` — those are supervisor-machine-only.

- **`fix_bash_aslr.ps1`** — ASLR exclusion fix script
  - Adds Exploit Guard process-level exclusions (`ForceRelocateImages = Off`) for Git Bash, MSYS2, and related executables.
  - Required when Mandatory ASLR is enforced by Intune/GPO — without it, `git`, `bash`, and Cygwin `fork()` fail with exit code `0xC0000142`.
  - May need to be rerun after Intune policy sync.

---

## 2026-06-17 (session 9 — Fix SQL GROUP BY error in /api/worked-report/xlsx)

### Fixed

- **HTTP 500 on `GET /api/worked-report/xlsx`** (`server/server.py`, lines 871–872)
  - Error: `pyodbc 8120 — Column 'agents.full_name' is invalid in the select list because it is not contained in either an aggregate function or the GROUP BY clause.`
  - Root cause: Detail query grouped only by `sl.agent_username`, but `COALESCE(a.full_name, ...)` and `COALESCE(a.team_leader, '')` were bare (non-aggregated) columns from the joined `agents` table.
  - Fix: wrapped both expressions in `MAX(...)`:
    - `MAX(COALESCE(a.full_name, sl.agent_username)) AS full_name`
    - `MAX(COALESCE(a.team_leader, '')) AS team_leader`
  - Summary query and all other endpoints untouched.

---

## 2026-06-17 (session 8 — Remove Import Agents UI section)

### Removed

- **Import Agents upload section** (`server/server.py`, Import/Admin tab)
  - Removed HTML: `<div class="import-box">` block (ex-lines 1112–1126) — included heading "Import Agents / Agenten importieren", description text, `<input type="file" id="importFile">`, Upload & Import button, Download Template button, and `<div id="importResult">` result container.
  - Removed JS: `async function uploadAgents()` (ex-lines 1405–1419) — exclusively called from the removed upload button; no other references in the file.
  - Backend endpoints (`/api/import-agents`, `/api/agents-template`) and all other Import tab content (Agent List, WIC Centers) are untouched.

---

## 2026-06-17 (session 7 — Manual check-in/logout timestamp fix)

### Fixed

- **Manual check-in storing UTC instead of local time** (`server/server.py`)
  - `POST /api/manual-checkin`: `agent_timestamp` was written using SQL `GETDATE()`, which returns UTC on this SQL Server instance (server clock is UTC, machine is UTC+2). Result: manual check-in appeared 2 hours behind kiosk check-ins.
  - Fix (line ~653): replaced `GETDATE()` in the VALUES clause with a `?` parameter; Python now passes `datetime.now()` which is correct local time. SQL parameter count increased from 5 to 6.

- **Manual logout using hardcoded UTC+2 workaround** (`server/server.py`)
  - `POST /api/manual-logout`: `agent_timestamp` was written using `DATEADD(hour,2,GETDATE())` — a fragile offset that would break on DST changes.
  - Fix (line ~671): same pattern — replaced with `?` parameter and Python's `datetime.now()`.

- **Unified rule**: `agent_timestamp` is now **always** stored as local time from the process that performs the action — kiosk clients send `datetime.now().isoformat()`, server manual actions now pass `datetime.now()` as a SQL parameter. `server_received` (DEFAULT GETDATE()) remains UTC as-is.

---

## 2026-06-17 (session 6 — Live Attendance 0-rows fix)

### Fixed

- **Live Attendance table showing 0 rows** (`server/server.py`)
  - Root cause 1: `db_get_attendance()` used `ORDER BY server_received DESC` in the `ROW_NUMBER()` window function. `server_received` is not guaranteed to exist in all DB deployments, causing a SQL exception at query time. Changed to `ORDER BY agent_timestamp DESC, id DESC` (both columns are always present).
  - Root cause 2: `emergency_acked` and `emergency_acked_by` columns were SELECTed from `status_log` but may not exist in older schemas. Added IF-NOT-EXISTS ALTER TABLE migrations for these columns (plus `server_received`, `teams_sent`, `email_sent`) to `db_init()`, wrapped in per-column try/except so a missing `status_log` table does not block server startup.
  - Root cause 3: `/api/attendance` endpoint had no `try/except`, so any SQL exception propagated as HTTP 500. The JS fetch received `{"detail":"..."}` (plain object) instead of an array, causing `renderLive()` to throw a silent `TypeError` when calling `.forEach` on a non-array. Added try/except returning `[]` on error.
  - Root cause 4: JS `initDashboard()` fetch and `refreshData()` both lacked error handling. Added `Array.isArray(d)` guard before calling `renderLive`/`updateCounters`, and added `.catch()` handlers to surface errors to the console instead of silently swallowing them.

- **`db_get_teams()` returning `null` values** (`server/server.py`)
  - Added `AND team_leader IS NOT NULL AND team_leader != ''` filter so agents with no team leader (e.g., Stojnic Nebojsa) do not appear as a misleading empty option in the TL dropdown.

---

## 2026-06-17 (session 4 — Schema migration + seed data)

### Added

- **5 new columns on `agents` table** — `primary_kid`, `secondary_kid`, `infosys_email`, `eon_email`, `wic_location`; added via `IF NOT EXISTS ALTER TABLE` in `db_init()` at server startup so existing rows are not lost.

- **`wic_centers` schema migration** — old schema (`name`, `address`, `open_time`, `close_time`) replaced by new schema (`city`, `location`, `address`, `monday`–`sunday`). `db_init()` detects the old schema by checking for `open_time` column and drops the table before recreating. Per-day hours are stored as free-text strings (e.g. `"09:00 - 17:00"`, `"Closed"`, `"09:30 - 12:00 / 14:00 - 16:00"`).

- **`scripts/seed_data.py`** — standalone seed script that reads `server_config.ini`, connects via pyodbc, ensures agent columns and `wic_centers` table exist, then UPSERTs 68 agents (match by `full_name`) and 43 WIC centers (match by `city + location`). Run with: `python scripts/seed_data.py` from `C:\ShiftKiosk`.

### Changed

- **`WicCenterPayload`** — fields updated to match new schema: `city` (required), `location`, `address`, `monday`–`sunday` (all optional strings).

- **`POST /api/wic-centers` / `PUT /api/wic-centers/{id}`** — INSERT/UPDATE now uses new column names.

- **`db_get_wic_coverage()`** — rewritten to use per-day hours: determines day of week from `filter_date`, reads the matching day column, extracts first/last `HH:MM` via regex, compares agent checkin/checkout in minutes. Returns `hours_str` (raw day string) in addition to `wic_open`/`wic_close`. Handles "Closed" days (no times → `covered=False`). Added `import re` to top-level imports.

- **`db_get_wic_centers()`** — ORDER BY changed from `name` to `city, location`.

- **WIC admin form** (Import/Admin tab) — replaced Name/Address/Opens/Closes fields with City, Location ID, Address, and Mon–Sun per-day text inputs.

- **WIC admin table** — columns changed to City, Location, Address, Mon–Fri summary, Actions.

- **`populateWicSelect()`** — dropdown now shows `city` only (location ID removed from display text).

- **`renderWicCoverage()`** — info bar now shows `data.hours_str` (the raw day schedule string) instead of parsed open/close times.

---

## 2026-06-17 (session 3 — WIC Coverage feature)

### Added

- **`wic_centers` table** (`server/server.py`) — created on server startup via `db_init()` using `IF NOT EXISTS`. Schema: `id`, `name`, `address`, `open_time` (TIME), `close_time` (TIME), `active` (soft-delete), `created_at`.

- **`GET /api/wic-centers`** — returns all active WIC centers (auth required).
- **`POST /api/wic-centers`** — creates a new WIC center (auth required). Body: `{name, address, open_time, close_time}`.
- **`PUT /api/wic-centers/{id}`** — updates an existing WIC center (auth required).
- **`DELETE /api/wic-centers/{id}`** — soft-deletes (sets `active=0`) a WIC center (auth required).
- **`GET /api/wic-coverage?date=&wic_id=`** — returns all active agents with their checkin/checkout for the given date and whether they covered the WIC hours (`checkin_time <= wic_open AND checkout_time >= wic_close`) (auth required).
- **`GET /api/wic-coverage/export/xlsx?date=&wic_id=&token=`** — returns an `.xlsx` file (openpyxl) with bilingual headers; covered rows have green background (`#C6EFCE`), uncovered rows red (`#FFC7CE`); "Covered" column: `YES / JA` or `NO / NEIN` (auth via token query param).

- **WIC Centers admin section** (`server/server.py` — Import/Admin tab) — new section below the agent list table. Shows all active WIC centers in a table with Edit / Delete buttons. "Add WIC Center" button opens an inline form with Name, Address, Opens (time), Closes (time) fields. Bilingual labels throughout.

- **WIC Coverage / WIC-Bericht tab** (`server/server.py` — 5th dashboard tab) — date picker (default: today), WIC center dropdown populated from `/api/wic-centers`, Load button, coverage results table, Export Excel button. Covered rows highlighted green, uncovered red. Summary line shows WIC name, date, hours, covered count.

- **`requirements.txt`** — created at project root with: `fastapi`, `uvicorn`, `pyodbc`, `openpyxl`, `httpx`, `requests`.

### Fixed

- **`_rows()` datetime.time serialization** (`server/server.py:86`) — added `__import__('datetime').time` to the `isinstance` check so SQL Server `TIME` column values are serialized to strings instead of raising a JSON encoding error.

### Changed

- **`switchTab()` JS** — extended from 4-element to 5-element array to include `'wic'`; opens WIC tab and calls `loadWicCenters()` to populate the dropdown.
- **Import/Admin tab** — now also calls `loadWicCenters()` when opened so the WIC admin table is always fresh.

---

## 2026-06-17 (session 2 — bug fixes)

### Changed

- **Rename "Done / Fertig" to "Off / Abwesend"** (`server/server.py`)
  - Counter tile label changed from "Done / Fertig" to "Off / Abwesend"
  - Status dropdown option `DONE` label changed from "Done / Fertig" to "Off / Abwesend"
  - `STATUS_LABELS.DONE` in JavaScript changed from `'Done / Fertig'` to `'Off / Abwesend'`
  - The internal `attendance_status` value `DONE` is unchanged (DB/API not affected)

- **Add Agent Name Filter** (`server/server.py`)
  - New text input `#agentFilter` added to the live attendance toolbar, labeled "Agent / Agent"
  - New JS variable `currentAgentFilter` added
  - New JS function `applyAgentFilter(v)` added
  - `renderLive()` updated to apply agent name filter (case-insensitive substring match on `full_name`)
  - Filter stacks with the existing TL and Status filters

- **Bilingual UI completeness** (`server/server.py`)
  - Tab labels updated: "Live Attendance" → "Live / Anwesenheit", "Shift Summary" → "Schicht / Uebersicht", "Audit Log" → "Audit / Protokoll"
  - Status dropdown options: "Not Checked In" → "Not Checked In / Nicht eingecheckt", "Emergency" → "Emergency / Notfall", "Auto Logout" → "Auto Logout / Auto Abmeldung"
  - `STATUS_LABELS.AUTO_LOGOUT` updated to include German: "Auto Logout / Auto Abmeldung"
  - Import tab table headers: added German translations for Full Name, Team Leader, Employee ID, Windows Username, Location, Active
  - Audit tab table headers: added German translations for Action, Performed By, Note
  - Summary tab header: "Auto Logout" → "Auto Logout / Auto Abmeldung"
  - Checkout cell "Active" → "Active / Aktiv"
  - Summary duration cell "Active" → "Active / Aktiv"
  - Reconnect banner: added German "wird wiederhergestellt..."
  - Refresh buttons in header and audit tab: added "/ Aktualisieren"
  - Confirm dialog messages: added German translations for check-in, log-off, and emergency acknowledgement

- **Dark / Light mode toggle** (`server/server.py`)
  - New `#themeBtn` button added to header navigation bar
  - CSS light mode block added (`body.light { ... }`) covering: body, header, counters, toolbar, tabs, table headers, rows, hover states, buttons, badges, import section, result box
  - New JS function `toggleTheme()` added: toggles `body.light` class, updates button label, persists to `localStorage` key `kiosk_theme`
  - On page load, saved theme is restored from `localStorage`
  - Dark mode remains the default

### Added

- **`GET /api/session` endpoint** (`server/server.py`) — issues a short-lived HMAC-SHA256-signed token (8-hour TTL). No auth required. Dashboard JS calls this on page load; the returned token is used for all subsequent API calls instead of the master key.

- **`GET /api/export/summary/csv` endpoint** (`server/server.py`) — accepts optional `date` and `token` query params; returns shift summary as CSV with bilingual column headers (`Agent / Agent`, `Date / Datum`, `Start / Beginn`, `End / Ende`, `Duration (min) / Dauer (min)`, `Auto Logout / Auto Abmeldung`). Fixes the 404 thrown by `exportSummaryCSV()`.

- **`GET /api/agents/export/csv` endpoint** (`server/server.py`) — accepts optional `tl`, `active`, and `token` query params; returns agent list as CSV with bilingual column headers. Fixes `exportAgentsCSV()` which previously returned JSON.

### Fixed

- **`exportSummaryCSV()` 404** (`server/server.py` — JS) — `window.open('/api/export/summary/csv?...')` now resolves to the new endpoint above. Session token appended as `?token=...` query param so the request passes auth.

- **`exportAgentsCSV()` JSON response** (`server/server.py` — JS) — updated to call `/api/agents/export/csv` (new endpoint) instead of `/api/agents`. Also now passes `showInactive` checkbox state and appends session token.

- **`exportAttendanceCSV()` 401** (`server/server.py` — JS) — `window.open()` cannot send headers; session token is now appended as `?token=...` query param. Pre-existing silent failure.

- **`db_get_attendance` ignoring `filter_date`** (`server/server.py:141`) — all five `CAST(GETDATE() AS DATE)` occurrences in the SQL replaced with `{d}` injected at build-time via `.format(d=d)`. When `filter_date` is provided `d = "CAST(? AS DATE)"` and the date is passed as a parameter 5 times; when None `d = "CAST(GETDATE() AS DATE)"` and no extra parameters are added. User-supplied value goes through `?` — no string interpolation.

- **Master API key visible in browser page source** (`server/server.py`) — `const API_KEY = 'hardcoded'` removed. Replaced with `let SESSION_TOKEN = ''` populated on page load from `/api/session`. All inline `{'X-API-Key':API_KEY}` fetch calls updated to `{'X-API-Key':SESSION_TOKEN}`. `verify_api_key` dependency now also accepts a `token` query parameter (used by `window.open()` export calls) and validates HMAC-signed session tokens in addition to the master key (kiosk clients continue to use the master key via `X-API-Key` header).

### Changed

- **`verify_api_key` dependency** (`server/server.py`) — now accepts auth via: (1) `X-API-Key` header equal to master key, (2) `X-API-Key` header with valid session token, or (3) `token` query parameter with valid session token. Kiosk clients are unaffected.

- **`imports`** (`server/server.py:4`) — added `hashlib`, `hmac`, `time` (all stdlib, no new pip packages).

- **N/A cleanup bug in `import_agents_from_excel`** (`server/server.py:263`)
  - The loop `for val in [emp_id, ...]: val = ''` was assigning to the loop variable only, leaving the original variables unchanged. Replaced with individual `if val in _na: val = ''` assignments for all four variables (`emp_id`, `loc`, `eng`, `win_usr`)

- **Hardcoded API key in init JS** (`server/server.py`)
  - Removed duplicate hardcoded `'FbHCS6VuEflvTKCgLUvvf-...'` strings in the page init fetch calls; replaced with the already-defined `HEADERS` constant
  - Removed redundant duplicate `/api/teams` fetch (already handled by `loadTeamDropdowns()`)
