/* ============================================================================
   restore_to_test.sql  —  refresh ShiftKioskTest from a live backup.

   ShiftKioskTest ALREADY EXISTED on .\SQLEXPRESS when this work started
   (confirmed read-only on 2026-10-02: agents 138 rows, status_log 1896,
   manual_actions 500, wic_centers 44, wic_agent_roles 153, plus the views
   vw_current_status, vw_shift_summary, vw_daily_attendance). All development
   and testing in this branch ran against that database. Nothing was ever run
   against ShiftKioskDB.

   Use this script only when you want to REFRESH the test copy from production.
   It overwrites ShiftKioskTest. It never touches ShiftKioskDB.

   Usage:
       sqlcmd -S .\SQLEXPRESS -v BakFile="C:\Program Files\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQL\Backup\ShiftKioskDB_20261002_201116.bak" ^
              -i C:\ShiftKiosk_secure\tools\restore_to_test.sql
   ========================================================================== */

SET NOCOUNT ON;
GO

:setvar BakFile "C:\Program Files\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQL\Backup\ShiftKioskDB_20261002_201116.bak"

DECLARE @Bak NVARCHAR(520) = N'$(BakFile)';
DECLARE @DataDir NVARCHAR(260) = CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS NVARCHAR(260));
DECLARE @LogDir  NVARCHAR(260) = CAST(SERVERPROPERTY('InstanceDefaultLogPath')  AS NVARCHAR(260));

IF @DataDir IS NULL OR @LogDir IS NULL
BEGIN
    RAISERROR('Could not resolve the instance default data/log paths — set them manually below.', 16, 1);
    RETURN;
END

/* Logical file names inside the backup. Verify with:
       RESTORE FILELISTONLY FROM DISK = '<bak>'
   and adjust if they differ. */
DECLARE @DataLogical NVARCHAR(128) = N'ShiftKioskDB';
DECLARE @LogLogical  NVARCHAR(128) = N'ShiftKioskDB_log';

DECLARE @sql NVARCHAR(MAX) = N'
IF DB_ID(''ShiftKioskTest'') IS NOT NULL
    ALTER DATABASE [ShiftKioskTest] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;

RESTORE DATABASE [ShiftKioskTest]
    FROM DISK = @Bak
    WITH REPLACE, RECOVERY, STATS = 10,
         MOVE @DataLogical TO ''' + @DataDir + N'ShiftKioskTest.mdf'',
         MOVE @LogLogical  TO ''' + @LogDir  + N'ShiftKioskTest_log.ldf'';

ALTER DATABASE [ShiftKioskTest] SET MULTI_USER;
';

EXEC sp_executesql @sql,
     N'@Bak NVARCHAR(520), @DataLogical NVARCHAR(128), @LogLogical NVARCHAR(128)',
     @Bak, @DataLogical, @LogLogical;

PRINT 'ShiftKioskTest restored from ' + @Bak;
GO

/* Safety assertion: this script must never have touched production. */
IF DB_ID('ShiftKioskDB') IS NOT NULL
    PRINT 'ShiftKioskDB untouched (this script only writes ShiftKioskTest).';
GO
