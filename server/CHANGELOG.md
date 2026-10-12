# CHANGELOG — Shift Kiosk Server

## 2026-10-12

### Fixed: every "now" comparison was off by the Berlin UTC offset (120 min in CEST)

**Root cause.** `status_log.agent_timestamp` is written by the kiosk as the agent
PC's local wall clock (Europe/Berlin). This SQL Server instance runs on a UTC
clock, so `GETDATE()`, `SYSDATETIME()` and `server_received`
(`DEFAULT GETDATE()`) are UTC. Comparing the two clocks directly shifted every
duration and every "today" test by the Berlin offset: +2 h in CEST, +1 h in CET.
Measured on the live database: `DATEDIFF(MINUTE, agent_timestamp,
server_received) = -120` for row after row.

**Impact before the fix** (live, 2026-10-12 09:50 Berlin):

- 21 rows in `vw_shift_summary` had a negative `duration_minutes`. A shift that
  had been running 49 minutes was displayed as "-2h 11m".
- `GETDATE()`-based "today" filters looked at the previous UTC day between 00:00
  and 02:00 Berlin, so `/api/attendance`, `/api/shift-status` and the WIC panels
  could read the wrong day.
- Hours Report totals were 2 h too low for every shift that was still open.

**Fix.** One expression, used everywhere the two clocks met:

```sql
CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
     AT TIME ZONE 'W. Europe Standard Time' AS datetime2)
```

(`BERLIN_NOW_SQL` / `BERLIN_NOW_DATE_SQL` in `server/server.py`, the same
expression in `server/security/store.py` and in both views).
`'W. Europe Standard Time'` is the Windows id for Europe/Berlin and carries the
CET/CEST rule, so SQL Server applies summer time and the expression stays correct
across the switch. The OS time zone, the SQL Server time zone and every existing
row were left untouched.

**Changed:** `server/server.py` (`db_get_logout_audit`, `db_get_wic_attendance`,
`db_get_attendance`, `db_get_shift_status`, `db_get_wic_agents`,
`/api/worked-report/xlsx`), `server/security/store.py` (`open_sessions_for`),
`db/views/vw_shift_summary.sql`, `db/views/vw_daily_attendance.sql` (newly
version-controlled), `db/views/2026-10-12_timezone_apply.sql`,
`db/views/2026-10-12_timezone_rollback.sql`, `tests/test_timezone_berlin.py`.

**Verified** on a clone of the live database (`ShiftKioskTest`) and then on live:
0 negative durations (was 21), the same five evidence rows correct before/after,
all reporting and export routes exercised, `tests/test_timezone_berlin.py` green.

**Separate defect, NOT caused by the clock — found while proving this one**
(reported, deliberately not changed): `vw_shift_summary` partitions by calendar
day, so an ON_SHIFT whose close lands on a later day (an overnight shift, or a
kiosk that queued events for days) never gets a `shift_end` in its own day,
stays "ongoing" forever and keeps accumulating duration. On 2026-10-12, 58 of
112 open rows already had such a later close. The clock fix changes the *number*
for those rows by 2 h; it does not remove the stuck "ongoing".
See `documentation/TIMEZONE_FIX_2026-10-12.md`.


### Changed: every time the user sees is now Europe/Berlin (ZADATAK 2)

The database keeps UTC — `server_received`, `manual_actions.performed_at`,
`emergency_acked_at`, `agents.created_at/updated_at` are unchanged on write.
Only the way out is converted, with the same `'W. Europe Standard Time'`
expression, so there is exactly one conversion implementation:

- **History** (`/api/history`) and its CSV export: `server_received` and
  `emergency_acked_at`; the `date` filter is now a Berlin calendar day.
- **Audit Log** (`/api/audit-log`): `performed_at` — the "who changed what, and
  when" column.
- **Agents CSV export**: `Created / Erstellt` and `Updated / Aktualisiert`.
- **Default date filters**: `_iso_week_bounds()` (Shift Summary, Worked Report),
  the 30-day Logout Audit window and the WIC Attendance default now come from
  `berlin_today()`, which reads the Berlin day out of SQL Server instead of the
  process-local clock, so a default range can never disagree with the Berlin days
  the reports are grouped by. `/api/today-holiday` and the Worked Report file
  name follow the same date.

Mechanism: the SQL selects `<berlin expression> AS <field>__berlin` next to the
untouched column, and `_berlin_display()` swaps them. The API column set is
unchanged and no SQL name is duplicated, so `ORDER BY` stays unambiguous.

Verified on the clone and on live (`verify_task2.py`, 13/13): for the rows the API
returned, the value was recomputed in SQL with the same expression and matched
string for string (DST-safe by construction), the October offset was exactly
+120 min, the history day filter returned only rows of that Berlin day, and the
default ranges ended on the Berlin day. Tests extended to 13 in
`tests/test_timezone_berlin.py`.


## 2026-06-23

### Fixed: WebSocket reconnect loop (server.py lines 917–935)

**Root cause 1 — swallowed init exception (was line 923):**
- `except Exception as e: log.error(f"WS init: {e}")` used f-string formatting on
  `WebSocketDisconnect`, whose `__str__` returns `""` → log showed `"WS init: "` with no message.
- After logging, execution continued past the failed init into the keepalive task and
  receive loop with a dead WebSocket — causing an immediate second failure.
- **Fix:** Split into `except WebSocketDisconnect` (INFO + early return) and
  `except Exception` (`log.error("WS init: %s", e, exc_info=True)` + early return).
  Both handlers call `manager.disconnect(ws)` and `return` so the dead socket is
  cleaned up immediately and no keepalive/receive loop is started on a broken connection.

**Root cause 2 — ConnectionResetError not caught in receive loop (was line 932):**
- `except WebSocketDisconnect: pass` only catches clean WebSocket close frames.
- `ConnectionResetError: [WinError 10054]` (remote host reset) propagated unhandled,
  causing uvicorn to log `Exception in callback _ProactorBasePipeTransport._call_connection_lost`.
- **Fix:** Changed to `except Exception: pass` to absorb both clean disconnects and
  TCP resets without crashing the handler or flooding the log.

**What was NOT the cause:**
- `ConnectionManager.broadcast()` already had correct per-client exception handling
  and dead-socket cleanup — no change needed there.
