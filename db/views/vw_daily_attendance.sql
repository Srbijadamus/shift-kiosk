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
