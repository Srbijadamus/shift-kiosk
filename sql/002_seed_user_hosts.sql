/* ============================================================================
   002_seed_user_hosts.sql
   Seeds sec_user_hosts from existing status_log history so that the
   "shift start from a host never seen for this username" anomaly check does
   not fire for every agent on day one.

   Idempotent: MERGE on (username, hostname). Re-running only refreshes
   last_seen / seen_count.

   Run AFTER 001_security_additive.sql, against the same database.
   Read-only with respect to status_log.
   ========================================================================== */

SET NOCOUNT ON;
GO

IF OBJECT_ID('dbo.sec_user_hosts','U') IS NULL
BEGIN
    RAISERROR('sec_user_hosts missing — run 001_security_additive.sql first.', 16, 1);
    RETURN;
END
GO

;WITH hist AS (
    SELECT  agent_username              AS username,
            agent_hostname              AS hostname,
            MIN(agent_timestamp)        AS first_seen,
            MAX(agent_timestamp)        AS last_seen,
            COUNT_BIG(*)                AS seen_count
    FROM    dbo.status_log
    WHERE   agent_username IS NOT NULL AND LTRIM(RTRIM(agent_username)) <> ''
      AND   agent_hostname IS NOT NULL AND LTRIM(RTRIM(agent_hostname)) <> ''
      /* 'MANUAL' is the literal hostname written by manual_checkin /
         manual_logout (server.py:1077-1081, 1096-1098), not a real device. */
      AND   agent_hostname <> 'MANUAL'
    GROUP BY agent_username, agent_hostname
)
MERGE dbo.sec_user_hosts AS tgt
USING hist AS src
   ON tgt.username = src.username AND tgt.hostname = src.hostname
WHEN MATCHED THEN
    UPDATE SET tgt.last_seen  = CASE WHEN src.last_seen > tgt.last_seen THEN src.last_seen ELSE tgt.last_seen END,
               tgt.seen_count = src.seen_count
WHEN NOT MATCHED BY TARGET THEN
    INSERT (username, hostname, first_seen, last_seen, approved, seen_count)
    VALUES (src.username, src.hostname, src.first_seen, src.last_seen, 1, src.seen_count);
GO

SELECT COUNT(*) AS seeded_user_host_pairs FROM dbo.sec_user_hosts;
GO

PRINT '002_seed_user_hosts.sql complete.';
GO
