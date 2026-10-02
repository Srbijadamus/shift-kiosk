/* ============================================================================
   backup_live_db.sql   —  RUN THIS YOURSELF, BEFORE ANYTHING ELSE.

   Takes a full COPY_ONLY backup of the live ShiftKioskDB. COPY_ONLY means it
   does not disturb any existing backup chain.

   Nothing in this delivery was run against ShiftKioskDB. This script is the
   safety net for the moment YOU decide to apply the migration to production.

   Usage (PowerShell, as a user with SQL rights):
       sqlcmd -S .\SQLEXPRESS -i C:\ShiftKiosk_secure\tools\backup_live_db.sql

   Override @BackupDir only if you want the file somewhere else; the SQL Server
   SERVICE account needs write access there, not you.
   ========================================================================== */

SET NOCOUNT ON;
GO

-- The SQL Server instance's own backup directory. Using the instance default
-- means the service account already has write access, which is the usual
-- reason a BACKUP statement fails.
DECLARE @BackupDir  NVARCHAR(260) =
    ISNULL(CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS NVARCHAR(260)),
           N'C:\Program Files\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQL\Backup');
DECLARE @Stamp      NVARCHAR(32)  = CONVERT(NVARCHAR(8),  GETDATE(), 112) + N'_' +
                                    REPLACE(CONVERT(NVARCHAR(8), GETDATE(), 108), N':', N'');
DECLARE @File       NVARCHAR(520) =
    CASE WHEN RIGHT(@BackupDir,1) IN ('\','/') THEN @BackupDir ELSE @BackupDir + N'\' END
    + N'ShiftKioskDB_' + @Stamp + N'.bak';

BACKUP DATABASE [ShiftKioskDB]
    TO DISK = @File
    WITH COPY_ONLY, INIT, COMPRESSION, CHECKSUM, STATS = 10,
         NAME = N'ShiftKioskDB pre-security-migration';

PRINT 'Backup written to: ' + @File;

/* Verify it is restorable before you trust it. */
RESTORE VERIFYONLY FROM DISK = @File WITH CHECKSUM;
PRINT 'RESTORE VERIFYONLY passed.';
GO
