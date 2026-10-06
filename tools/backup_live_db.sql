/* ============================================================================
   backup_live_db.sql   —  RUN THIS YOURSELF, BEFORE ANYTHING ELSE.

   Takes a full COPY_ONLY backup of a ShiftKiosk database. COPY_ONLY means it
   does not disturb any existing backup chain.

   FIX (2026-10-06): the previous version used WITH COMPRESSION. SQL Server
   Express does NOT support backup compression and answers
       Msg 1844: BACKUP DATABASE WITH COMPRESSION is not supported on Express Edition
       Msg 3013: BACKUP DATABASE is terminating abnormally.
   so no file was ever created — yet the script still PRINTed
   "RESTORE VERIFYONLY passed." and sqlcmd exited 0. Several "verified" backups
   from 06.10.2026 therefore never existed. This version:
     1. never requests COMPRESSION (correct on Express and on Standard alike);
     2. confirms the .bak file really exists after BACKUP;
     3. raises a level-16 error when BACKUP or RESTORE VERIFYONLY fails, so with
        the required -b switch sqlcmd exits non-zero;
     4. prints the success line ONLY after RESTORE VERIFYONLY really passed.

   Usage (PowerShell, as a user with SQL rights):
       sqlcmd -S .\SQLEXPRESS -b -i C:\ShiftKiosk_secure\tools\backup_live_db.sql -v DbName="ShiftKioskDB"

   -b is REQUIRED: without it sqlcmd still exits 0 when a statement errors.
   -v DbName="..." is REQUIRED too: sqlcmd refuses to run a script that mentions
   an undefined scripting variable, so there is no silent default.

   Back up the test database instead:
       sqlcmd -S .\SQLEXPRESS -b -i <this file> -v DbName="ShiftKioskTest"

   The output directory is NOT a sqlcmd variable on purpose: sqlcmd splits a
   -v value on ':' and rejects any Windows path (verified 2026-10-06), so a
   -v BackupDir would look supported and then fail. Change the fallback literal
   in the declaration below if the instance default is ever wrong.

   The SQL Server SERVICE account (NT Service\MSSQL$SQLEXPRESS) needs write
   access to the output directory, not you. The default is the instance's own
   backup directory, which already has that access. The file name stays
   ShiftKioskDB_<stamp>.bak because the database is what is being backed up.
   ========================================================================== */

SET NOCOUNT ON;
SET XACT_ABORT ON;
GO

/* -- Fail fast on a bad parameter, before anything is written ---------------- */
DECLARE @Target NVARCHAR(128) = NULLIF(LTRIM(RTRIM(N'$(DbName)')), N'');
IF @Target IS NULL SET @Target = N'ShiftKioskDB';
IF DB_ID(@Target) IS NULL
BEGIN
    RAISERROR(N'Database [%s] does not exist. Nothing was backed up.', 16, 1, @Target);
    SET NOEXEC ON;
END
GO

/* ------------------------------------------------------------------ BACKUP -- */
DECLARE @DbName    NVARCHAR(128) = NULLIF(LTRIM(RTRIM(N'$(DbName)')), N'');
IF @DbName IS NULL SET @DbName = N'ShiftKioskDB';

DECLARE @BackupDir NVARCHAR(260) =
    CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS NVARCHAR(260));
IF @BackupDir IS NULL OR LTRIM(RTRIM(@BackupDir)) = N''
    SET @BackupDir = N'C:\Program Files\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQL\Backup';

DECLARE @Stamp NVARCHAR(32) = CONVERT(NVARCHAR(8), GETDATE(), 112) + N'_' +
                              REPLACE(CONVERT(NVARCHAR(8), GETDATE(), 108), N':', N'');
DECLARE @File  NVARCHAR(520) =
    CASE WHEN RIGHT(LTRIM(RTRIM(@BackupDir)), 1) IN (N'\', N'/')
         THEN LTRIM(RTRIM(@BackupDir)) ELSE LTRIM(RTRIM(@BackupDir)) + N'\' END
    + N'ShiftKioskDB_' + @Stamp + N'.bak';

BACKUP DATABASE @DbName
    TO DISK = @File
    WITH COPY_ONLY, INIT, CHECKSUM, STATS = 10,
         NAME = N'ShiftKioskDB pre-security-migration';

IF @@ERROR <> 0
BEGIN
    RAISERROR(N'BACKUP DATABASE failed. No success is reported.', 16, 1);
    SET NOEXEC ON;
END

/* A BACKUP that "succeeded" but wrote nothing must never be reported as good. */
DECLARE @Exists INT = 0;
EXEC master.dbo.xp_fileexist @File, @Exists OUTPUT;
IF @Exists <> 1
BEGIN
    RAISERROR(N'BACKUP reported success but the target file does not exist. Treat as FAILED.', 16, 1);
    SET NOEXEC ON;
END
PRINT 'Backup written to: ' + @File;

/* Hand the exact path to the verification batch below, so it verifies THE file
   this run produced and not merely the newest .bak in the folder. */
IF OBJECT_ID('tempdb..ShiftKioskBackupPath') IS NOT NULL
    DROP TABLE tempdb..ShiftKioskBackupPath;
CREATE TABLE tempdb..ShiftKioskBackupPath (path NVARCHAR(520));
INSERT INTO tempdb..ShiftKioskBackupPath (path) VALUES (@File);
GO

/* --------------------------------------------------------- RESTORE VERIFY -- */
DECLARE @File NVARCHAR(520) = (SELECT TOP 1 path FROM tempdb..ShiftKioskBackupPath);

IF @File IS NULL OR @File = N''
BEGIN
    RAISERROR(N'No backup file path was recorded by the BACKUP step. Nothing was verified.', 16, 1);
    SET NOEXEC ON;
END

PRINT 'Verifying: ' + @File;
RESTORE VERIFYONLY FROM DISK = @File WITH CHECKSUM;

IF @@ERROR <> 0
BEGIN
    RAISERROR(N'RESTORE VERIFYONLY did NOT pass. Do not trust this backup.', 16, 1);
    SET NOEXEC ON;
END
GO

PRINT 'RESTORE VERIFYONLY passed.';
GO
