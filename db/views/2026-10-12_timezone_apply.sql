-- 2026-10-12 — ShiftKiosk timezone fix: deploy both views.
--
-- Why: this SQL Server instance runs on a UTC clock, while
-- status_log.agent_timestamp is the kiosk's Europe/Berlin wall clock. Every
-- place where the two clocks met was off by the Berlin offset (+2 h CEST /
-- +1 h CET). Both views now use the current Europe/Berlin wall clock via
-- 'W. Europe Standard Time' (the Windows id for Europe/Berlin, which carries the
-- CET/CEST rule), exactly like server.py's BERLIN_NOW_SQL.
--
-- Only view definitions change. No table, no column and no row is touched, and
-- the SQL Server time zone is not changed.
--
-- Run (holds for ShiftKioskTest and for ShiftKioskDB; the -b is required):
--   sqlcmd -S .\SQLEXPRESS -b -d ShiftKioskTest -i 2026-10-12_timezone_apply.sql
--   sqlcmd -S .\SQLEXPRESS -b -d ShiftKioskDB   -i 2026-10-12_timezone_apply.sql
--
-- Roll back with 2026-10-12_timezone_rollback.sql (same command, other file).

-- ===================== vw_shift_summary =====================
GO

-- vw_shift_summary — GRC fix (2026-09-15), Fix 2 (duration calculation).
--                        Timezone fix (2026-10-12).
--
-- APPLIED to the running database (verified 2026-10-12: the stored definition
-- matched this file before the timezone fix below). This file remains the
-- definition that is deployed together with the server.py restart (see
-- db_get_attendance / db_get_shift_summary in server/server.py).
--
-- Background: previously the live database had this corrected definition
-- applied ahead of the code/server restart, which was inconsistent with the
-- currently-deployed server.py (still using the pre-fix duration logic).
-- The live view was reverted back to the original (pre-fix) definition on
-- 2026-09-15 so the database matches the currently running server code.
-- Original definition backed up to:
--   C:\ShiftKiosk_backups\vw_shift_summary_backup_before_fix2.sql
--
-- Prior to this change, view/schema definitions were not version-controlled
-- in this repository (see PROJECT_DOCUMENTATION.md: "View ne postoji u bazi"
-- / "CREATE VIEW ručno (schema nije u repozitorijumu)"). This file starts
-- versioning the view so future changes are reviewable and deployable
-- alongside the server code that depends on them.
--
-- Fix rationale (2026-09-15): a duplicate ON_SHIFT row with no intervening
-- close/pause (e.g. the kiosk re-logging the agent in after a Windows Update
-- restart, while the previous shift was never closed) must not have the gap
-- between the two ON_SHIFT rows counted as worked duration. This CTE looks ahead
-- (LEAD) to the next status_log row per (agent_username, agent_hostname,
-- work_date); when an ON_SHIFT segment is immediately followed by another
-- ON_SHIFT (no OFF/PAUSE/AUTO_LOGOUT in between), that segment contributes
-- 0 minutes instead of merging into the total.
--
-- Fix rationale (2026-10-12, timezone): an ON_SHIFT that has no closing event in
-- its own day was closed with GETDATE(). GETDATE()/SYSDATETIME() are UTC on this
-- instance while agent_timestamp is the kiosk's Europe/Berlin wall clock, so
-- every open segment was measured against a clock two hours (CEST) or one hour
-- (CET) behind it. A shift that had been running for 49 minutes was reported as
-- "-2h 11m"; 21 rows had a negative duration on 2026-10-12. The segment is now
-- closed with the current Europe/Berlin wall clock, which is the same clock the
-- kiosk wrote agent_timestamp with. 'W. Europe Standard Time' is the Windows id
-- for Europe/Berlin and carries the CET/CEST rule, so SQL Server applies summer
-- time and the expression stays correct across the switch. Rows are untouched
-- and the SQL instance's own time zone is not changed.
--
-- Deploy / roll back with:
--   db/views/2026-10-12_timezone_apply.sql
--   db/views/2026-10-12_timezone_rollback.sql

CREATE OR ALTER VIEW vw_shift_summary AS
WITH ordered AS (
    SELECT
        agent_username, agent_hostname, status, agent_timestamp, id,
        CAST(agent_timestamp AS DATE) AS work_date,
        LEAD(status) OVER (PARTITION BY agent_username, agent_hostname, CAST(agent_timestamp AS DATE)
                            ORDER BY agent_timestamp, id) AS next_status,
        LEAD(agent_timestamp) OVER (PARTITION BY agent_username, agent_hostname, CAST(agent_timestamp AS DATE)
                            ORDER BY agent_timestamp, id) AS next_timestamp
    FROM status_log
)
SELECT
    agent_username,
    agent_hostname,
    work_date,
    MIN(CASE WHEN status = 'ON_SHIFT' THEN agent_timestamp END) AS shift_start,
    MAX(CASE WHEN status IN ('OFF','AUTO_LOGOUT') THEN agent_timestamp END) AS shift_end,
    -- GRC fix (2026-09-15): a duplicate ON_SHIFT with no intervening close/pause
    -- (e.g. logged again after a Windows Update restart) must not merge the gap
    -- between the two ON_SHIFT rows into the worked duration.
    -- Timezone fix (2026-10-12): the open segment ends at the current
    -- Europe/Berlin wall clock, NOT at GETDATE() (which is UTC here).
    SUM(CASE
            WHEN status = 'ON_SHIFT' AND next_status = 'ON_SHIFT' THEN 0
            WHEN status = 'ON_SHIFT' THEN DATEDIFF(MINUTE, agent_timestamp,
                     ISNULL(next_timestamp,
                            CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2)))
            ELSE 0
        END) AS duration_minutes,
    MAX(CASE WHEN status = 'AUTO_LOGOUT' THEN 1 ELSE 0 END) AS was_auto_logout
FROM ordered
GROUP BY agent_username, agent_hostname, work_date;
GO

-- ===================== vw_daily_attendance =====================
GO

-- vw_daily_attendance — timezone fix (2026-10-12).
--
-- This view was created by hand and was not version-controlled. It is recorded
-- here for the first time together with the timezone fix, so the change is
-- reviewable and reversible like the other views.
--
-- NOT used by server.py (nothing in the repository references it; verified
-- 2026-10-12). It is fixed anyway because it contained the same clock mismatch
-- as vw_shift_summary: agent_timestamp is the kiosk's Europe/Berlin wall clock
-- while GETDATE() is UTC on this instance, so "today" was wrong between 00:00
-- and 02:00 Berlin and an open visit was measured against a clock two hours
-- (CEST) behind. 'W. Europe Standard Time' is the Windows id for Europe/Berlin
-- and carries the CET/CEST rule, so SQL Server applies summer time.
--
-- Deploy / roll back with:
--   db/views/2026-10-12_timezone_apply.sql
--   db/views/2026-10-12_timezone_rollback.sql

CREATE OR ALTER VIEW vw_daily_attendance AS
SELECT a.id AS agent_id, a.full_name, a.team_leader, a.windows_username,
       a.employee_id, a.location,
       CAST(CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2) AS DATE) AS work_date,
       sl.status AS current_status, sl.agent_timestamp AS last_event_time,
       first_on.agent_timestamp AS checkin_time,
       last_off.agent_timestamp AS checkout_time,
       CASE
         WHEN sl.status IN ('OFF','AUTO_LOGOUT') THEN 'DONE'
         WHEN sl.status = 'EMERGENCY' THEN 'EMERGENCY'
         WHEN sl.status = 'SICK_LEAVE' THEN 'SICK'
         WHEN sl.status = 'ON_SHIFT' THEN 'ACTIVE'
         ELSE 'NOT_CHECKED_IN'
       END AS attendance_status,
       DATEDIFF(MINUTE, first_on.agent_timestamp,
         ISNULL(last_off.agent_timestamp,
                CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                     AT TIME ZONE 'W. Europe Standard Time' AS datetime2))) AS minutes_on_shift
FROM agents a
LEFT JOIN (
  SELECT agent_username, status, agent_timestamp,
         ROW_NUMBER() OVER (PARTITION BY agent_username ORDER BY server_received DESC) AS rn
  FROM status_log
  WHERE CAST(agent_timestamp AS DATE) = CAST(CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2) AS DATE)
) sl ON a.windows_username=sl.agent_username AND sl.rn=1
LEFT JOIN (
  SELECT agent_username, MIN(agent_timestamp) AS agent_timestamp
  FROM status_log WHERE status='ON_SHIFT'
  AND CAST(agent_timestamp AS DATE)=CAST(CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2) AS DATE)
  GROUP BY agent_username
) first_on ON a.windows_username=first_on.agent_username
LEFT JOIN (
  SELECT agent_username, MAX(agent_timestamp) AS agent_timestamp
  FROM status_log WHERE status IN ('OFF','AUTO_LOGOUT')
  AND CAST(agent_timestamp AS DATE)=CAST(CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2) AS DATE)
  GROUP BY agent_username
) last_off ON a.windows_username=last_off.agent_username
WHERE a.active=1;
GO
