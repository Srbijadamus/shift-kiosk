# ShiftKiosk 120-minute defect — root cause, proof, fix, deploy, rollback

Date: 2026-10-12 · Repo: `C:\ShiftKiosk_secure` (branch `security/kiosk-hardening`)
Deployed to: `C:\ShiftKiosk\server\server.py` + database `ShiftKioskDB`
Commits: `100236a` (code, views, tests) and the documentation commit that adds
this file (see `git log`).

---

## 1. What was wrong

`status_log.agent_timestamp` is written by the kiosk as **the agent PC's local
wall clock — Europe/Berlin**. On this host the **SQL Server clock is UTC**:

```
SYSUTCDATETIME()  2026-10-12 07:46:34
SYSDATETIME()     2026-10-12 07:46:34      <- same: the instance runs on UTC
GETDATE()         2026-10-12 07:46:34
SYSDATETIMEOFFSET()  2026-10-12 07:46:34 +00:00
Windows OS        (UTC+01:00) Amsterdam, Berlin, Bern, Rom, Stockholm, Wien,
                  daylight saving active -> 09:46 local
```

So `GETDATE()`, `SYSDATETIME()` and `status_log.server_received`
(`DEFAULT GETDATE()`) are UTC, while `agent_timestamp` is Berlin. Every place
where the two clocks met was wrong by the Berlin offset: **+120 min in CEST,
+60 min in CET**.

Measured directly on the live database — the signature is the constant `-120`:

```
agent_username  status     agent_timestamp       server_received       diff
O9045           ON_SHIFT   2026-10-12 09:44:05   2026-10-12 07:44:06   -120
E22918          ON_SHIFT   2026-10-12 09:42:00   2026-10-12 07:41:47   -121
A69798          ON_SHIFT   2026-10-12 09:39:07   2026-10-12 07:39:07   -120
A81394          ON_SHIFT   2026-10-12 09:05:11   2026-10-12 07:05:11   -120
...             (every row of the 2026-10-12 shift start wave)
```

### Consequences before the fix

| Surface | Symptom |
|---|---|
| Shift Summary (`vw_shift_summary.duration_minutes`) | An open shift is closed with `ISNULL(next_timestamp, GETDATE())` → negative duration. **21 rows** had `duration_minutes < 0`; live count at deploy time: 19. |
| Shift Summary / Hours Report | A shift running 49 minutes was displayed as **"-2h 11m"**. |
| "Today" queries (`db_get_attendance`, `db_get_shift_status`, `db_get_wic_agents`) | `CAST(agent_timestamp AS DATE) = CAST(GETDATE() AS DATE)` → between **00:00 and 02:00 Berlin** they read the **previous UTC day**. |
| `/api/worked-report/xlsx` | "Today / last 7 / last 14 days" windows shifted by the same day boundary. |
| `security/store.py: open_sessions_for` | `agent_timestamp >= DATEADD(MINUTE, -?, SYSDATETIME())` → the concurrent-session window was two hours off. |
| `vw_daily_attendance` (unused but present) | Same two defects. |

---

## 2. Proof on five concrete rows

Harness: `.tmp-kiosk-tz/evidence_tz.py` (read-only). It re-runs the exact body of
`vw_shift_summary` with the "now" expression as a parameter, so the same rows can
be evaluated with the **old** clock (`GETDATE()`, UTC) and the **new** clock
(Europe/Berlin wall clock). Pinned cases additionally filter
`server_received <= <instant>` so a historical snapshot is reconstructed exactly.

### 2a. Live pre/post (same rows, live database, real clock)

| ID | Agent / host | work_date | first ON_SHIFT | last close | PRE (UTC clock) | POST (Berlin clock) |
|---|---|---|---|---|---|---|
| R1 | O9045 / DESKTOP-BO1O1SI | 2026-10-12 | 09:44:05 | NULL (running) | **-106** → "-2h 14m" | **15** → "0h 15m" |
| R2 | S69307 / CPCS69307-BQT8Y | 2026-10-11 | 18:21:50 | 20:48:58 | 147 → "2h 27m" | 147 → "2h 27m" *(unchanged, closed row)* |
| R3 | A74221 / CPCA74221-WUKVK | 2026-10-09 | 07:08:10 | NULL (stuck) | 4370 → "72h 50m" | 4491 → "74h 51m" |
| R4 | K40212 / DESKTOP-PLQ6PR1 | 2026-10-10 | 22:30:53 | NULL (stuck) | 2008 → "33h 28m" | 2129 → "35h 29m" |
| R5 | K40212 / DESKTOP-PLQ6PR1 | 2026-10-09 | 07:02:51 | 15:09:54 | 459 → "7h 39m" | 459 → "7h 39m" *(unchanged, closed row)* |

Whole-view census, `work_date >= 2026-09-15`:
`OLD (GETDATE/UTC) = 21 negative rows` → `NEW (Berlin) = 0`.
Live immediately after deploy: **19 → 0**.

R2/R5 are the control: a shift closed inside its own day is unaffected, which
shows the change is surgical — it only moves the *comparison with "now"*.

### 2b. The named example "-2h -11m" of 11.10 — reproduced

The user's row is **S69307 / CPCS69307-BQT8Y, work_date 2026-10-11**. That
morning the agent checked in at 18:22:48 Berlin and the panel was opened while
the shift was still open. Reconstructed as-of **11.10 19:11:48 Berlin**
(= 17:11:48 UTC), with only the rows the database had received by then:

| clock | duration_minutes | rendered by the dashboard (`Math.floor(d/60)+'h '+(d%60)+'m'`) |
|---|---|---|
| OLD `GETDATE()` (UTC) | **-70** | **-2h -10m** (the reported "-2h -11m" is the same row one minute later) |
| NEW Berlin | **+50** | **0h 50m** — the real elapsed time |

The sign is the whole story: the shift had been running 49–50 minutes; the old
arithmetic subtracted the full 120-minute offset and reported it as negative.

### 2c. The named example "ongoing 48h" of 09.10 — the value was the clock, the flag was not

The user's row is **A74221 / CPCA74221-WUKVK, work_date 2026-10-09**
(first ON_SHIFT 07:08:10). Reconstructed as-of **11.10 09:08:00 Berlin**
(= 07:08:00 UTC):

| clock | duration_minutes | rendered |
|---|---|---|
| OLD `GETDATE()` (UTC) | **2880** | **48h 0m** ← exactly the number reported |
| NEW Berlin | **3000** | **50h 0m** |

The real elapsed time from 09.10 07:08:10 to 11.10 09:08:00 is 50 h, so the
48 h the user saw was the 2-hour shortfall of the UTC comparison. **But the
"ongoing" flag on that row was not the clock's fault** — see §3.

---

## 3. Two defects that are NOT caused by the clock (found while proving §2)

### 3.1 `vw_shift_summary` splits shifts by calendar day

The CTE partitions by `CAST(agent_timestamp AS DATE)`, and an ON_SHIFT only gets a
`shift_end` from an `OFF`/`AUTO_LOGOUT` **inside the same day**. A close that lands
on a later day never closes the row, so:

* the row stays `is_ongoing = 1` **forever**, and
* its duration keeps growing (`A74221/09.10` now reads 74h 51m; `K40212/10.10`
  reads 35h 29m and grows every minute).

Measured on 2026-10-12: **58 of 112** rows flagged "ongoing" already had a close
row in `status_log` on a later calendar day. Examples:

| Agent / host | day | first ON_SHIFT | close that exists later | close received (UTC) | lag |
|---|---|---|---|---|---|
| A74221 / CPCA74221-WUKVK | 2026-10-09 | 07:08:10 | 2026-10-10 17:39:42 AUTO_LOGOUT | 2026-10-12 05:09:53 | **2130 min** (queued ~35 h) |
| K40212 / DESKTOP-PLQ6PR1 | 2026-10-10 | 22:30:53 | 2026-10-12 00:53:51 AUTO_LOGOUT | 2026-10-11 22:53:51 | normal |
| B29243 / DESKTOP-AKTNQDG | 2026-10-09 | 08:26:27 | 2026-10-12 08:30:22 OFF | 2026-10-12 06:30:22 | normal |
| A65023 / CPCA65023-IXSQY | 2026-10-09 | 16:44:49 | 2026-10-10 03:45:28 AUTO_LOGOUT | 2026-10-10 01:45:29 | normal |

Two contributing causes, both outside the timezone fix:

1. **Structural**: the day partition. A shift crossing midnight, or closed the next
   morning, is split; the earlier day never sees its close.
2. **Data/timing**: kiosks that queue events while offline/suspended deliver them
   hours or days later (`A74221`: 35 h late), and some closings never arrive at all
   (`A79647 / DESKTOP-4G0B7KB` has no close after 2026-09-29 at all).

**Deliberately not changed here.** Re-pairing a close with an earlier day would
credit that day with the whole gap (34 h of "work" for `A74221`) — a reporting
decision, not a clock bug. Recommendation, in order of preference:

* **Option A (data)**: treat an ON_SHIFT with no close in its own day as a
  *missing check-out* rather than ongoing work — cap the segment at the 11 h
  auto-logout rule the kiosk already implements, and flag the row. This also fixes
  the "logout before login" rows below.
* **Option B (mechanical)**: pair the close with the *open segment*, whichever day
  it falls in, and split the duration across the days it spans.
* **Side effect already visible**: on `2026-10-12` two rows show a logout **earlier
  than** the login (`B29243` 08:30:22 < 08:31:00; `K40212` 00:53:51 < 07:48:30)
  because a previous night's close is the day's `MAX(OFF)`. Those two rows also
  make `vw_daily_attendance` report a negative duration (the only 2 negatives left
  anywhere after this fix; 0 of them are clock-caused).

---

## 4. The fix

One canonical expression, used everywhere the two clocks meet:

```sql
CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
     AT TIME ZONE 'W. Europe Standard Time' AS datetime2)
```

* `SYSUTCDATETIME()` is unambiguously UTC, so the instance's own time zone no
  longer matters and the expression stays correct if that clock is ever changed.
* `'W. Europe Standard Time'` is the **Windows id for Europe/Berlin** and carries
  the CET/CEST rule, so **SQL Server** applies summer time. Nothing computes an
  offset by hand; `AT TIME ZONE` is verified in both directions (§5).
* The **OS time zone** and the **SQL Server time zone were not changed**, and
  **no table, column or row was modified**. `server_received`, `performed_at`,
  `emergency_acked_at` and `agents.updated_at` stay UTC in the database.

### Files changed

| File | Change |
|---|---|
| `server/server.py` | `BERLIN_NOW_SQL`, `BERLIN_NOW_DATE_SQL`, `berlin_from_utc_sql()`, `_berlin_display()`; applied in `db_get_logout_audit` (open-day filter), `db_get_wic_attendance` (open visit), `db_get_attendance` (default "today"), `db_get_shift_status` (2 × "today"), `db_get_wic_agents` (5 × "today"), `export_worked_report_xlsx` (today/7d/14d). |
| `server/security/store.py` | `BERLIN_NOW_SQL`; `open_sessions_for()` uses it instead of `SYSDATETIME()`. |
| `db/views/vw_shift_summary.sql` | Open segment closed with the Berlin clock; header updated (the old "NOT YET APPLIED" note was stale — the live definition did match the file). |
| `db/views/vw_daily_attendance.sql` | **Newly version-controlled**; same fix (the view was created by hand and was not in the repo). |
| `db/views/2026-10-12_timezone_apply.sql` | Deploy script for both views (`CREATE OR ALTER`, idempotent). |
| `db/views/2026-10-12_timezone_rollback.sql` | **Byte-accurate** pre-fix definitions of both views, captured from the live database. |
| `tests/test_timezone_berlin.py` | 10 regression tests: source shape (the three defective patterns must not return; views must not use `GETDATE()`), plus DST and Berlin-day-boundary proof executed by the real SQL Server. |
| `server/CHANGELOG.md` | Dated entry. |

---

## 5. Test on a clone of the live database

Procedure (documented in `KIOSK_NG_ROLLOUT.md`, "Backup baze i druga instanca servera"):

```powershell
# 1. backup the live DB (COPY_ONLY, verified)
sqlcmd -S .\SQLEXPRESS -b -i C:\ShiftKiosk_secure\tools\backup_live_db.sql -v DbName="ShiftKioskDB"
# 2. refresh the clone from that exact file
sqlcmd -S .\SQLEXPRESS -b -i <restore script with the literal .bak path>
# 3. apply the fixed views to the clone
sqlcmd -S .\SQLEXPRESS -b -f 65001 -d ShiftKioskTest -i C:\ShiftKiosk_secure\db\views\2026-10-12_timezone_apply.sql
# 4. run the patched server against the clone (test config: port 8011, notifications off)
$env:SHIFTKIOSK_CONFIG='C:\ShiftKiosk_secure\server\server_config.test.ini'
$env:SHIFTKIOSK_LOG='<temp>\server.test.log'
& C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe C:\ShiftKiosk_secure\server\server.py
```

Result on the clone: **34/34** checks passed (`.tmp-kiosk-tz/verify_clone.py`) —
0 negative durations in both views, the five rows matching the corrected
arithmetic, DST correct in July (12:00 UTC → 14:00) and January (→ 13:00), the
Berlin-day boundary proven at 00:30 and 01:30 local, every reporting and export
route exercised (`/api/attendance`, `/api/summary`, `/api/worked-report`,
`/api/logout-audit`, `/api/wic-attendance`, `/api/history`, `/api/audit-log`,
`/api/export/*`, `/api/logout-audit/{csv,xlsx}`, `/api/wic-attendance/{csv,xlsx}`,
`/api/worked-report/{csv,xlsx}`), plus `/dashboard` and the `/api/shift-status`
kiosk contract.

Kiosk **ingest** was tested on the clone by writing to the clone only
(`.tmp-kiosk-tz/verify_kiosk_ingest.py`): POST `/api/status` ON_SHIFT → the kiosk
sees its own open shift, the dashboard shows the agent ACTIVE with a
non-negative duration, POST OFF → the shift closes. 5/5 passed; the synthetic
rows were deleted from the clone afterwards.

`tests/test_timezone_berlin.py`: **10/10 OK**.

### Rollback proven

```powershell
sqlcmd -S .\SQLEXPRESS -b -f 65001 -d ShiftKioskTest -i C:\ShiftKiosk_secure\db\views\2026-10-12_timezone_rollback.sql
#   -> negative durations reappear: 19   (proves the rollback restores the old behaviour)
sqlcmd -S .\SQLEXPRESS -b -f 65001 -d ShiftKioskTest -i C:\ShiftKiosk_secure\db\views\2026-10-12_timezone_apply.sql
#   -> 0
```

---

## 6. Production deploy (2026-10-12 09:59 Berlin)

Sequence actually executed (`.tmp-kiosk-tz/deploy_tz_live.ps1`):

1. Recorded the pre-deploy state: `server.py` SHA-256
   `37F62DFE039B51386FAD433F56BE74F24471D37CAD8F717F104E7F253738FCB4`,
   `ShiftKioskServer` Running, listener PID 13000.
2. Backed up rollback artifacts to `C:\ShiftKiosk_backups\pre-tz-20261012\`:
   `server.py.live-pre-tz`, `server.py.fixed`, both view scripts,
   `test_timezone_berlin.py`.
3. Copied `C:\ShiftKiosk_secure\server\server.py` → `C:\ShiftKiosk\server\server.py`
   (verified by hash: now `2FB928C9F033822F2D2CCB11CE227AA4404225B060370428191A764D1702E3A5`).
4. Applied both views to `ShiftKioskDB` → negative durations `19 → 0`.
5. `schtasks /End /TN ShiftKioskServer`, then checked port 8000 really was free
   (the documented orphan-process pitfall) — it was, so no `taskkill` was needed.
6. `schtasks /Run /TN ShiftKioskServer`, waited for `/health` → OK after 20 s,
   new listener PID **16876**, process
   `"…Python312-32\python.exe" C:\ShiftKiosk\server\server.py`.
7. Verified: **35/35** live checks passed — the same five rows, all reporting and
   export routes, `/dashboard` (200, 134 109 bytes), and the tunnel the kiosks use
   (`https://ssr7tm2l-8000.euw.devtunnels.ms/health` → `{"status":"ok"}`, `/dashboard` → 200).
8. Server log after the restart: clean; no `open_sessions_for failed`, no traceback.

**Kiosks were not touched** — no kiosk file, package or scheduled task was
modified, and the kiosk ingest path was verified (on the clone) before/after.

### Rollback, if it is ever needed

```powershell
# 1. restore the server code
Copy-Item C:\ShiftKiosk_backups\pre-tz-20261012\server.py.live-pre-tz C:\ShiftKiosk\server\server.py -Force
# 2. restore the two views
sqlcmd -S .\SQLEXPRESS -b -f 65001 -d ShiftKioskDB -i C:\ShiftKiosk_backups\pre-tz-20261012\2026-10-12_timezone_rollback.sql
# 3. restart exactly as the runbook says, and free port 8000 if the watchdog orphaned a process
schtasks /End /TN ShiftKioskServer
Start-Sleep 5
Get-NetTCPConnection -LocalPort 8000 -State Listen   # if a PID is still there: taskkill /PID <pid> /F
schtasks /Run /TN ShiftKioskServer
Start-Sleep 40
Invoke-RestMethod http://localhost:8000/health
```

Rollback is complete without touching any row: the fix stores nothing new.

---

## 7. Residual risk / follow-ups

1. **Day-partition defect (§3)** — still open by decision. It is the reason rows
   stay "ongoing" forever; the timezone fix corrected their *value* by 2 h but
   did not remove the flag. Needs a reporting decision (Option A or B above).
2. **`00:00–02:00 Berlin` behaviour changed**: "today" now means the Berlin day,
   which is what the UI and the RTM process expect; any consumer that assumed the
   UTC day around midnight will now see one more day of rows in that window —
   that is the correction, not a regression.
3. **`vw_daily_attendance`** was unused in the repository (nothing references it);
   it is now version-controlled and fixed so the next reader does not inherit the
   same trap.
4. **`agent_timestamp` remains a *local* wall clock.** It is correct for a
   single-timezone fleet. If a kiosk is ever deployed outside Europe/Berlin, the
   stored clock becomes ambiguous; the durable fix is for the client to send an
   offset (or UTC) and for the server to store UTC. That changes the kiosk
   protocol and was explicitly out of scope here.
