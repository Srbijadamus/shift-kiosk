/* ============================================================================
   backup_live_db.sql   —  RUN THIS YOURSELF, BEFORE ANYTHING ELSE.

   Takes a full COPY_ONLY backup of the live ShiftKioskDB. COPY_ONLY means it
   does not disturb any existing backup chain.

   Nothing in this delivery was run against ShiftKioskDB. This script is the
   safety net for the moment YOU decide to apply the migration to production.

   Usage (PowerShell, as a user with SQL rights):
       sqlcmd -S .\SQLEXPRESS -i C:\ShiftKiosk_secure\tools\backup_live_db.sql

   Adjust @BackupDir if C:\SQLBackup does not exist or is not writable by the
   SQL Server service account. The SERVICE account needs write access, not you.
   ========================================================================== */

SET NOCOUNT ON;
GO

DECLARE @BackupDir  NVARCHAR(260) = N'C:\SQLBackup';
DECLARE @Stamp      NVARCHAR(32)  = CONVERT(NVARCHAR(8),  GETDATE(), 112) + N'_' +
                                    REPLACE(CONVERT(NVARCHAR(8), GETDATE(), 108), N':', N'');
DECLARE @File       NVARCHAR(520) = @BackupDir + N'\ShiftKioskDB_' + @Stamp + N'.bak';

/* Create the folder if the instance allows xp_create_subdir (it normally does). */
BEGIN TRY
    EXEC master.dbo.xp_create_subdir @BackupDir;
END TRY
BEGIN CATCH
    PRINT 'Could not create ' + @BackupDir + ' — create it manually and grant the SQL service account write access.';
END CATCH

BACKUP DATABASE [ShiftKioskDB]
    TO DISK = @File
    WITH COPY_ONLY, INIT, COMPRESSION, CHECKSUM, STATS = 10,
         NAME = N'ShiftKioskDB pre-security-migration';

PRINT 'Backup written to: ' + @File;

/* Verify it is restorable before you trust it. */
RESTORE VERIFYONLY FROM DISK = @File WITH CHECKSUM;
PRINT 'RESTORE VERIFYONLY passed.';
GO
