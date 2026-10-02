/* ============================================================================
   001_security_additive.sql
   ShiftKiosk security hardening — ADDITIVE, IDEMPOTENT migration.

   Rules honoured:
     * Nothing is dropped, renamed or altered in type. Only CREATE TABLE
       IF NOT EXISTS-style guards and ADD COLUMN guards.
     * Safe to run repeatedly; every statement is guarded.
     * Rollback: 001_security_additive_rollback.sql

   Target: ShiftKioskTest (test) / ShiftKioskDB (production, AFTER a backup).
   NEVER run against production without running tools/backup_live_db.sql first.

   Existing schema confirmed read-only against ShiftKioskTest on 2026-10-02:
     agents(17 cols), status_log(17), manual_actions(6),
     wic_centers(14), wic_agent_roles(6)
   ========================================================================== */

SET NOCOUNT ON;
GO

/* ---------------------------------------------------------------------------
   1. status_log.client_version
   The client already sends client_version (StatusPayload, server.py:966) and
   the server discards it (INSERT at server.py:98-107). Storing it is the only
   way to tell a legacy kiosk from a new one, which is the retirement criterion
   for the legacy credential.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.status_log','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.columns
                   WHERE object_id = OBJECT_ID('dbo.status_log') AND name = 'client_version')
BEGIN
    ALTER TABLE dbo.status_log ADD client_version NVARCHAR(32) NULL;
    PRINT '  + status_log.client_version added';
END
ELSE PRINT '  = status_log.client_version already present';
GO

/* status_log.device_id — which enrolled device sent the event (NULL = legacy). */
IF OBJECT_ID('dbo.status_log','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.columns
                   WHERE object_id = OBJECT_ID('dbo.status_log') AND name = 'device_id')
BEGIN
    ALTER TABLE dbo.status_log ADD device_id NVARCHAR(64) NULL;
    PRINT '  + status_log.device_id added';
END
ELSE PRINT '  = status_log.device_id already present';
GO

/* ---------------------------------------------------------------------------
   2. manual_actions — server-observed actor next to the client-supplied claim.
   performed_by is kept untouched for compatibility (it is read by
   db_get_audit_log, server.py:490-496) but is filled from the session once
   supervisor auth is in enforce mode.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.manual_actions','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.columns
                   WHERE object_id = OBJECT_ID('dbo.manual_actions') AND name = 'actor_account')
BEGIN
    ALTER TABLE dbo.manual_actions ADD actor_account NVARCHAR(64) NULL;
    PRINT '  + manual_actions.actor_account added';
END
ELSE PRINT '  = manual_actions.actor_account already present';
GO

IF OBJECT_ID('dbo.manual_actions','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.columns
                   WHERE object_id = OBJECT_ID('dbo.manual_actions') AND name = 'actor_role')
BEGIN
    ALTER TABLE dbo.manual_actions ADD actor_role NVARCHAR(20) NULL;
    PRINT '  + manual_actions.actor_role added';
END
ELSE PRINT '  = manual_actions.actor_role already present';
GO

IF OBJECT_ID('dbo.manual_actions','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.columns
                   WHERE object_id = OBJECT_ID('dbo.manual_actions') AND name = 'actor_ip')
BEGIN
    ALTER TABLE dbo.manual_actions ADD actor_ip NVARCHAR(64) NULL;
    PRINT '  + manual_actions.actor_ip added';
END
ELSE PRINT '  = manual_actions.actor_ip already present';
GO

/* ---------------------------------------------------------------------------
   3. sec_observation_log — the inventory + evidence trail.
   Written from an in-memory buffer by a background flusher, so the per-request
   cost is one deque append. Never blocks a request.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.sec_observation_log','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_observation_log (
        id              BIGINT IDENTITY(1,1) PRIMARY KEY,
        ts              DATETIME2      NOT NULL CONSTRAINT DF_sec_obs_ts DEFAULT SYSUTCDATETIME(),
        credential_type NVARCHAR(24)   NOT NULL,   -- none|legacy_key|session_token|device_token|supervisor|unknown
        source_ip       NVARCHAR(64)   NULL,       -- SERVER-OBSERVED, not client-supplied
        hostname        NVARCHAR(128)  NULL,       -- client-supplied on legacy, device-bound on new
        agent_username  NVARCHAR(128)  NULL,       -- client-supplied claim
        client_version  NVARCHAR(32)   NULL,
        device_id       NVARCHAR(64)   NULL,
        method          NVARCHAR(10)   NOT NULL,
        path            NVARCHAR(256)  NOT NULL,
        status_code     INT            NULL,
        decision        NVARCHAR(16)   NOT NULL,   -- allow | would_block | block
        rule_id         NVARCHAR(64)   NULL,
        reason          NVARCHAR(256)  NULL
    );
    PRINT '  + sec_observation_log created';
END
ELSE PRINT '  = sec_observation_log already present';
GO

IF OBJECT_ID('dbo.sec_observation_log','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_obs_ts' AND object_id=OBJECT_ID('dbo.sec_observation_log'))
    CREATE NONCLUSTERED INDEX IX_sec_obs_ts ON dbo.sec_observation_log (ts DESC);
GO
IF OBJECT_ID('dbo.sec_observation_log','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_obs_cred_host' AND object_id=OBJECT_ID('dbo.sec_observation_log'))
    CREATE NONCLUSTERED INDEX IX_sec_obs_cred_host ON dbo.sec_observation_log (credential_type, hostname) INCLUDE (ts, client_version);
GO
IF OBJECT_ID('dbo.sec_observation_log','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_obs_decision' AND object_id=OBJECT_ID('dbo.sec_observation_log'))
    CREATE NONCLUSTERED INDEX IX_sec_obs_decision ON dbo.sec_observation_log (decision, ts DESC);
GO

/* ---------------------------------------------------------------------------
   4. sec_kiosk_registry — one row per (hostname, credential_type).
   This is the "which kiosks still use the legacy path" answer. Upserted from
   the same background flusher; a single indexed row touch, no scan.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.sec_kiosk_registry','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_kiosk_registry (
        id              INT IDENTITY(1,1) PRIMARY KEY,
        hostname        NVARCHAR(128)  NOT NULL,
        credential_type NVARCHAR(24)   NOT NULL,
        client_version  NVARCHAR(32)   NULL,
        device_id       NVARCHAR(64)   NULL,
        last_source_ip  NVARCHAR(64)   NULL,
        first_seen      DATETIME2      NOT NULL CONSTRAINT DF_sec_reg_first DEFAULT SYSUTCDATETIME(),
        last_seen       DATETIME2      NOT NULL CONSTRAINT DF_sec_reg_last  DEFAULT SYSUTCDATETIME(),
        request_count   BIGINT         NOT NULL CONSTRAINT DF_sec_reg_count DEFAULT 0
    );
    PRINT '  + sec_kiosk_registry created';
END
ELSE PRINT '  = sec_kiosk_registry already present';
GO

IF OBJECT_ID('dbo.sec_kiosk_registry','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='UX_sec_registry_host_cred' AND object_id=OBJECT_ID('dbo.sec_kiosk_registry'))
    CREATE UNIQUE NONCLUSTERED INDEX UX_sec_registry_host_cred
        ON dbo.sec_kiosk_registry (hostname, credential_type);
GO

/* ---------------------------------------------------------------------------
   5. sec_devices — per-device tokens. Only the SHA-256 hash is stored.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.sec_devices','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_devices (
        id            INT IDENTITY(1,1) PRIMARY KEY,
        device_id     NVARCHAR(64)  NOT NULL,
        hostname      NVARCHAR(128) NOT NULL,
        token_hash    CHAR(64)      NOT NULL,          -- SHA-256 hex of the token
        bound_username NVARCHAR(128) NULL,             -- learned on first use (TOFU)
        created_at    DATETIME2     NOT NULL CONSTRAINT DF_sec_dev_created DEFAULT SYSUTCDATETIME(),
        created_by    NVARCHAR(64)  NULL,
        last_seen     DATETIME2     NULL,
        last_source_ip NVARCHAR(64) NULL,
        revoked_at    DATETIME2     NULL,
        revoked_by    NVARCHAR(64)  NULL,
        note          NVARCHAR(256) NULL
    );
    PRINT '  + sec_devices created';
END
ELSE PRINT '  = sec_devices already present';
GO

IF OBJECT_ID('dbo.sec_devices','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='UX_sec_devices_device_id' AND object_id=OBJECT_ID('dbo.sec_devices'))
    CREATE UNIQUE NONCLUSTERED INDEX UX_sec_devices_device_id ON dbo.sec_devices (device_id);
GO
IF OBJECT_ID('dbo.sec_devices','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_devices_token' AND object_id=OBJECT_ID('dbo.sec_devices'))
    CREATE NONCLUSTERED INDEX IX_sec_devices_token ON dbo.sec_devices (token_hash) INCLUDE (device_id, revoked_at);
GO

/* ---------------------------------------------------------------------------
   6. sec_accounts — supervisor accounts (TEAM_LEAD / RTM / DEV only).
   Password: PBKDF2-HMAC-SHA256. TOTP secret: DPAPI machine-scope blob.
   No self-registration: rows are created only by tools/admin_cli.py.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.sec_accounts','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_accounts (
        id              INT IDENTITY(1,1) PRIMARY KEY,
        username        NVARCHAR(64)   NOT NULL,
        display_name    NVARCHAR(128)  NOT NULL,
        role            NVARCHAR(20)   NOT NULL,     -- TEAM_LEAD | RTM | DEV
        kid             NVARCHAR(20)   NULL,         -- links to Pulse AppUserRoles.Kid
        team_leader     NVARCHAR(128)  NULL,         -- TEAM_LEAD scope: agents.team_leader value
        pwd_algo        NVARCHAR(32)   NOT NULL CONSTRAINT DF_sec_acc_algo DEFAULT 'pbkdf2_sha256',
        pwd_iterations  INT            NOT NULL CONSTRAINT DF_sec_acc_iter DEFAULT 600000,
        pwd_salt        VARBINARY(32)  NOT NULL,
        pwd_hash        VARBINARY(32)  NOT NULL,
        must_change_pwd BIT            NOT NULL CONSTRAINT DF_sec_acc_mcp  DEFAULT 1,
        totp_secret_enc VARBINARY(1024) NULL,        -- DPAPI machine-scope blob
        totp_enrolled   BIT            NOT NULL CONSTRAINT DF_sec_acc_totp DEFAULT 0,
        failed_count    INT            NOT NULL CONSTRAINT DF_sec_acc_fail DEFAULT 0,
        locked_until    DATETIME2      NULL,
        is_active       BIT            NOT NULL CONSTRAINT DF_sec_acc_act  DEFAULT 1,
        is_break_glass  BIT            NOT NULL CONSTRAINT DF_sec_acc_bg   DEFAULT 0,
        created_at      DATETIME2      NOT NULL CONSTRAINT DF_sec_acc_cre  DEFAULT SYSUTCDATETIME(),
        updated_at      DATETIME2      NULL,
        last_login_at   DATETIME2      NULL
    );
    PRINT '  + sec_accounts created';
END
ELSE PRINT '  = sec_accounts already present';
GO

IF OBJECT_ID('dbo.sec_accounts','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='UX_sec_accounts_username' AND object_id=OBJECT_ID('dbo.sec_accounts'))
    CREATE UNIQUE NONCLUSTERED INDEX UX_sec_accounts_username ON dbo.sec_accounts (username);
GO

/* 7. sec_recovery_codes — single-use, stored hashed. */
IF OBJECT_ID('dbo.sec_recovery_codes','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_recovery_codes (
        id         INT IDENTITY(1,1) PRIMARY KEY,
        account_id INT       NOT NULL,
        code_hash  CHAR(64)  NOT NULL,
        created_at DATETIME2 NOT NULL CONSTRAINT DF_sec_rc_created DEFAULT SYSUTCDATETIME(),
        used_at    DATETIME2 NULL
    );
    PRINT '  + sec_recovery_codes created';
END
ELSE PRINT '  = sec_recovery_codes already present';
GO

IF OBJECT_ID('dbo.sec_recovery_codes','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_rc_account' AND object_id=OBJECT_ID('dbo.sec_recovery_codes'))
    CREATE NONCLUSTERED INDEX IX_sec_rc_account ON dbo.sec_recovery_codes (account_id, used_at);
GO

/* 8. sec_sessions — supervisor sessions, server-side invalidation. */
IF OBJECT_ID('dbo.sec_sessions','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_sessions (
        id          INT IDENTITY(1,1) PRIMARY KEY,
        sid_hash    CHAR(64)      NOT NULL,          -- SHA-256 of the cookie value
        account_id  INT           NOT NULL,
        role        NVARCHAR(20)  NOT NULL,
        created_at  DATETIME2     NOT NULL CONSTRAINT DF_sec_sess_created DEFAULT SYSUTCDATETIME(),
        expires_at  DATETIME2     NOT NULL,
        last_seen   DATETIME2     NULL,
        source_ip   NVARCHAR(64)  NULL,
        revoked_at  DATETIME2     NULL
    );
    PRINT '  + sec_sessions created';
END
ELSE PRINT '  = sec_sessions already present';
GO

IF OBJECT_ID('dbo.sec_sessions','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='UX_sec_sessions_sid' AND object_id=OBJECT_ID('dbo.sec_sessions'))
    CREATE UNIQUE NONCLUSTERED INDEX UX_sec_sessions_sid ON dbo.sec_sessions (sid_hash);
GO

/* 9. sec_auth_events — every login, failed login, logout, role change. */
IF OBJECT_ID('dbo.sec_auth_events','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_auth_events (
        id         BIGINT IDENTITY(1,1) PRIMARY KEY,
        ts         DATETIME2     NOT NULL CONSTRAINT DF_sec_ae_ts DEFAULT SYSUTCDATETIME(),
        event      NVARCHAR(32)  NOT NULL,   -- login_ok|login_fail|logout|lockout|role_change|pwd_change|totp_reset|device_enrol|device_revoke
        username   NVARCHAR(64)  NULL,
        role       NVARCHAR(20)  NULL,
        source_ip  NVARCHAR(64)  NULL,       -- SERVER-OBSERVED
        detail     NVARCHAR(256) NULL
    );
    PRINT '  + sec_auth_events created';
END
ELSE PRINT '  = sec_auth_events already present';
GO

IF OBJECT_ID('dbo.sec_auth_events','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_ae_ts' AND object_id=OBJECT_ID('dbo.sec_auth_events'))
    CREATE NONCLUSTERED INDEX IX_sec_ae_ts ON dbo.sec_auth_events (ts DESC);
GO

/* 10. sec_anomalies — log-only detections + alert hook stub. */
IF OBJECT_ID('dbo.sec_anomalies','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_anomalies (
        id         BIGINT IDENTITY(1,1) PRIMARY KEY,
        ts         DATETIME2     NOT NULL CONSTRAINT DF_sec_an_ts DEFAULT SYSUTCDATETIME(),
        kind       NVARCHAR(48)  NOT NULL,   -- new_host_for_user|concurrent_session|device_user_mismatch|device_host_mismatch|unknown_username
        severity   NVARCHAR(16)  NOT NULL CONSTRAINT DF_sec_an_sev DEFAULT 'info',
        username   NVARCHAR(128) NULL,
        hostname   NVARCHAR(128) NULL,
        device_id  NVARCHAR(64)  NULL,
        source_ip  NVARCHAR(64)  NULL,
        detail     NVARCHAR(512) NULL,
        alerted_at DATETIME2     NULL
    );
    PRINT '  + sec_anomalies created';
END
ELSE PRINT '  = sec_anomalies already present';
GO

IF OBJECT_ID('dbo.sec_anomalies','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_sec_an_ts' AND object_id=OBJECT_ID('dbo.sec_anomalies'))
    CREATE NONCLUSTERED INDEX IX_sec_an_ts ON dbo.sec_anomalies (ts DESC);
GO

/* 11. sec_user_hosts — the TOFU map used by the new_host anomaly check.
   Seeded from history by 002_seed_user_hosts.sql so day one is not all alarms. */
IF OBJECT_ID('dbo.sec_user_hosts','U') IS NULL
BEGIN
    CREATE TABLE dbo.sec_user_hosts (
        id         INT IDENTITY(1,1) PRIMARY KEY,
        username   NVARCHAR(128) NOT NULL,
        hostname   NVARCHAR(128) NOT NULL,
        first_seen DATETIME2     NOT NULL CONSTRAINT DF_sec_uh_first DEFAULT SYSUTCDATETIME(),
        last_seen  DATETIME2     NOT NULL CONSTRAINT DF_sec_uh_last  DEFAULT SYSUTCDATETIME(),
        approved   BIT           NOT NULL CONSTRAINT DF_sec_uh_appr  DEFAULT 1,
        seen_count BIGINT        NOT NULL CONSTRAINT DF_sec_uh_cnt   DEFAULT 1
    );
    PRINT '  + sec_user_hosts created';
END
ELSE PRINT '  = sec_user_hosts already present';
GO

IF OBJECT_ID('dbo.sec_user_hosts','U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='UX_sec_uh_user_host' AND object_id=OBJECT_ID('dbo.sec_user_hosts'))
    CREATE UNIQUE NONCLUSTERED INDEX UX_sec_uh_user_host ON dbo.sec_user_hosts (username, hostname);
GO

PRINT '001_security_additive.sql complete.';
GO
