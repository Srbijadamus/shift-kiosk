-- vw_shift_summary — GRC fix (2026-09-15), Fix 2 (duration calculation).
--
-- NOT YET APPLIED to the running database. This file is the definition to be
-- deployed together with the server.py restart for Fix 2 (see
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
-- Fix rationale: a duplicate ON_SHIFT row with no intervening close/pause
-- (e.g. the kiosk re-logging the agent in after a Windows Update restart,
-- while the previous shift was never closed) must not have the gap between
-- the two ON_SHIFT rows counted as worked duration. This CTE looks ahead
-- (LEAD) to the next status_log row per (agent_username, agent_hostname,
-- work_date); when an ON_SHIFT segment is immediately followed by another
-- ON_SHIFT (no OFF/PAUSE/AUTO_LOGOUT in between), that segment contributes
-- 0 minutes instead of merging into the total.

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
    SUM(CASE
            WHEN status = 'ON_SHIFT' AND next_status = 'ON_SHIFT' THEN 0
            WHEN status = 'ON_SHIFT' THEN DATEDIFF(MINUTE, agent_timestamp, ISNULL(next_timestamp, GETDATE()))
            ELSE 0
        END) AS duration_minutes,
    MAX(CASE WHEN status = 'AUTO_LOGOUT' THEN 1 ELSE 0 END) AS was_auto_logout
FROM ordered
GROUP BY agent_username, agent_hostname, work_date;
