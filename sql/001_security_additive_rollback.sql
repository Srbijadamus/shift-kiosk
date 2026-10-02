/* ============================================================================
   001_security_additive_rollback.sql
   Reverses 001_security_additive.sql. Idempotent.

   WHAT IT DOES
     * Drops the nine sec_* tables this migration created.
     * Drops the five columns it added (status_log.client_version,
       status_log.device_id, manual_actions.actor_account/actor_role/actor_ip),
       including their indexes/constraints.

   WHAT IT DOES NOT DO
     * It never touches agents, wic_centers, wic_agent_roles, the views, or any
       pre-existing column of status_log / manual_actions.

   DATA LOSS WARNING
     Dropping sec_observation_log and sec_kiosk_registry destroys the legacy-usage
     evidence that gates key rotation, and dropping sec_accounts destroys the
     supervisor accounts. If you only want to STOP the new behaviour, do NOT run
     this script — set every flag to off in server_config.ini [Security] and
     restart. That is the real rollback; this script is for removing the schema.
   ========================================================================== */

SET NOCOUNT ON;
GO

/* --- columns ------------------------------------------------------------- */

IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.status_log') AND name = 'client_version')
BEGIN
    ALTER TABLE dbo.status_log DROP COLUMN client_version;
    PRINT '  - status_log.client_version dropped';
END
GO

IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.status_log') AND name = 'device_id')
BEGIN
    ALTER TABLE dbo.status_log DROP COLUMN device_id;
    PRINT '  - status_log.device_id dropped';
END
GO

IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.manual_actions') AND name = 'actor_account')
BEGIN
    ALTER TABLE dbo.manual_actions DROP COLUMN actor_account;
    PRINT '  - manual_actions.actor_account dropped';
END
GO

IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.manual_actions') AND name = 'actor_role')
BEGIN
    ALTER TABLE dbo.manual_actions DROP COLUMN actor_role;
    PRINT '  - manual_actions.actor_role dropped';
END
GO

IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.manual_actions') AND name = 'actor_ip')
BEGIN
    ALTER TABLE dbo.manual_actions DROP COLUMN actor_ip;
    PRINT '  - manual_actions.actor_ip dropped';
END
GO

/* --- tables (children first) --------------------------------------------- */

IF OBJECT_ID('dbo.sec_recovery_codes','U')  IS NOT NULL BEGIN DROP TABLE dbo.sec_recovery_codes;  PRINT '  - sec_recovery_codes dropped';  END
GO
IF OBJECT_ID('dbo.sec_sessions','U')        IS NOT NULL BEGIN DROP TABLE dbo.sec_sessions;        PRINT '  - sec_sessions dropped';        END
GO
IF OBJECT_ID('dbo.sec_accounts','U')        IS NOT NULL BEGIN DROP TABLE dbo.sec_accounts;        PRINT '  - sec_accounts dropped';        END
GO
IF OBJECT_ID('dbo.sec_auth_events','U')     IS NOT NULL BEGIN DROP TABLE dbo.sec_auth_events;     PRINT '  - sec_auth_events dropped';     END
GO
IF OBJECT_ID('dbo.sec_anomalies','U')       IS NOT NULL BEGIN DROP TABLE dbo.sec_anomalies;       PRINT '  - sec_anomalies dropped';       END
GO
IF OBJECT_ID('dbo.sec_user_hosts','U')      IS NOT NULL BEGIN DROP TABLE dbo.sec_user_hosts;      PRINT '  - sec_user_hosts dropped';      END
GO
IF OBJECT_ID('dbo.sec_devices','U')         IS NOT NULL BEGIN DROP TABLE dbo.sec_devices;         PRINT '  - sec_devices dropped';         END
GO
IF OBJECT_ID('dbo.sec_kiosk_registry','U')  IS NOT NULL BEGIN DROP TABLE dbo.sec_kiosk_registry;  PRINT '  - sec_kiosk_registry dropped';  END
GO
IF OBJECT_ID('dbo.sec_observation_log','U') IS NOT NULL BEGIN DROP TABLE dbo.sec_observation_log; PRINT '  - sec_observation_log dropped'; END
GO

PRINT '001_security_additive_rollback.sql complete.';
GO
