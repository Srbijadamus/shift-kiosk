"""Regression tests for the Europe/Berlin timezone fix (2026-10-12).

The defect: status_log.agent_timestamp is the kiosk's Europe/Berlin wall clock,
while GETDATE()/SYSDATETIME() are UTC on this SQL Server instance (verified:
SYSDATETIMEOFFSET() = +00:00 while the Windows OS is Europe/Berlin). Every
comparison of the two clocks was therefore off by the Berlin offset, so an open
shift was reported as "-2h 11m", the "today" queries looked at the previous UTC
day between 00:00 and 02:00 Berlin, and the Hours Report totals were two hours
per open shift too low. On 2026-10-12 the live view returned 21 negative
durations; after the fix: 0.

Two levels, so this file is useful on a machine with no SQL Server too:
  * source level  — always runs; pins the shape of the fix so it cannot be
    removed by a later edit without a failing test.
  * database level — runs against ShiftKioskTest when the instance is reachable;
    proves the CET/CEST rule and the Berlin day boundary with the real SQL
    Server, which is what actually decides the numbers.

    python tests/test_timezone_berlin.py
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server" / "server.py"
STORE = ROOT / "server" / "security" / "store.py"
VIEWS = [ROOT / "db" / "views" / "vw_shift_summary.sql",
         ROOT / "db" / "views" / "vw_daily_attendance.sql"]
APPLY = ROOT / "db" / "views" / "2026-10-12_timezone_apply.sql"
ROLLBACK = ROOT / "db" / "views" / "2026-10-12_timezone_rollback.sql"

BERLIN_NOW = "CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'W. Europe Standard Time' AS datetime2)"


class SourceTests(unittest.TestCase):
    def test_server_defines_the_berlin_clock(self):
        src = SERVER.read_text(encoding="utf-8")
        self.assertIn("BERLIN_NOW_SQL", src)
        self.assertIn("'W. Europe Standard Time'", src)
        self.assertIn("SYSUTCDATETIME() AT TIME ZONE 'UTC'", src)
        # the date form must be derived from the same expression, not re-typed
        self.assertIn('BERLIN_NOW_DATE_SQL = "CAST(" + BERLIN_NOW_SQL + " AS DATE)"', src)

    def test_no_query_compares_the_utc_clock_with_agent_timestamp(self):
        """The three shapes that caused the defect must not come back."""
        for path in (SERVER, STORE):
            src = path.read_text(encoding="utf-8")
            self.assertNotIn("CAST(agent_timestamp AS DATE)=CAST(GETDATE() AS DATE)", src)
            self.assertNotIn("CAST(agent_timestamp AS DATE) = CAST(GETDATE() AS DATE)", src)
            self.assertNotIn("DATEADD(MINUTE, -?, SYSDATETIME())", src)
            for m in re.finditer(r"DATEDIFF\(MINUTE,[^)]*agent_timestamp[^)]*GETDATE\(\)", src):
                self.fail("%s still measures agent_timestamp against GETDATE(): %s"
                          % (path.name, m.group(0)))

    def test_no_view_measures_agent_timestamp_against_getdate(self):
        for path in VIEWS:
            text = path.read_text(encoding="utf-8")
            body = "\n".join(ln for ln in text.splitlines()
                             if not ln.lstrip().startswith("--"))
            self.assertNotIn("GETDATE()", body,
                             "%s still uses GETDATE() in the view body" % path.name)
            self.assertNotIn("SYSDATETIME()", body.replace("SYSUTCDATETIME()", ""),
                             "%s still uses SYSDATETIME() in the view body" % path.name)
            self.assertIn("AT TIME ZONE 'W. Europe Standard Time'", body)

    def test_store_uses_the_same_expression_as_server(self):
        store = STORE.read_text(encoding="utf-8")
        server = SERVER.read_text(encoding="utf-8")
        expr = re.search(r'BERLIN_NOW_SQL = \("([^"]+)"\s*\n\s*"([^"]+)"\)', store)
        self.assertIsNotNone(expr, "store.py has no BERLIN_NOW_SQL")
        joined = expr.group(1) + expr.group(2)
        self.assertIn("W. Europe Standard Time", joined)
        self.assertIn("W. Europe Standard Time", server)

    def test_display_helper_keeps_the_api_column_set(self):
        src = SERVER.read_text(encoding="utf-8")
        self.assertIn("def berlin_from_utc_sql(", src)
        self.assertIn("def _berlin_display(", src)
        self.assertIn('AT TIME ZONE \'W. Europe Standard Time\' AS datetime2)', src)

    def test_apply_and_rollback_scripts_exist_and_agree(self):
        self.assertTrue(APPLY.exists(), "missing %s" % APPLY.name)
        self.assertTrue(ROLLBACK.exists(), "missing %s" % ROLLBACK.name)
        apply_body = "\n".join(ln for ln in APPLY.read_text(encoding="utf-8").splitlines()
                               if not ln.lstrip().startswith("--"))
        rollback_text = ROLLBACK.read_text(encoding="utf-8")
        for view in ("vw_shift_summary", "vw_daily_attendance"):
            self.assertIn("CREATE OR ALTER VIEW %s" % view, apply_body)
            self.assertIn("CREATE OR ALTER VIEW %s" % view, rollback_text)
        # The fixed SQL must not use either UTC clock for agent_timestamp ...
        self.assertNotIn("GETDATE()", apply_body)
        self.assertNotIn("SYSDATETIME()", apply_body)
        # ... while the rollback keeps the pre-fix text, GETDATE() included.
        self.assertIn("GETDATE()", rollback_text)

    def test_stored_utc_fields_are_rendered_in_berlin(self):
        """ZADATAK 2: everything the user sees is Europe/Berlin, storage stays UTC."""
        src = SERVER.read_text(encoding="utf-8")
        for field in ("server_received", "emergency_acked_at", "performed_at",
                      "created_at", "updated_at"):
            present = ('berlin_from_utc_sql("%s")' % field in src
                       or 'berlin_from_utc_sql("ma.%s")' % field in src)
            self.assertTrue(present, "%s is not converted on the way out" % field)
        self.assertIn('_berlin_display(_rows(cur), "server_received", "emergency_acked_at")', src)
        self.assertIn('_berlin_display(_rows(cur), "performed_at")', src)
        self.assertIn('_berlin_display(_rows(cur), "created_at", "updated_at")', src)
        # the columns must still be written in UTC, never in local time
        self.assertIn('("server_received",   "DATETIME DEFAULT GETDATE()")', src)

    def test_default_date_filters_use_the_berlin_day(self):
        """The default ranges must be Berlin days, not the process-local clock."""
        src = SERVER.read_text(encoding="utf-8")
        self.assertIn("def berlin_today()", src)
        self.assertIn("today = berlin_today()", src)
        self.assertNotIn("today = _date.today()", src)
        self.assertNotIn("_date.today().isoformat()", src)
        self.assertNotIn("datetime.today()", src)


class DatabaseTests(unittest.TestCase):
    """Runs only where SQL Server with ShiftKioskTest is reachable."""

    @classmethod
    def setUpClass(cls):
        try:
            import pyodbc
            cls.cn = pyodbc.connect(
                r"DRIVER={ODBC Driver 17 for SQL Server};SERVER=localhost\SQLEXPRESS;"
                r"DATABASE=ShiftKioskTest;Trusted_Connection=yes", timeout=5,
                autocommit=True)
        except Exception as exc:                      # pragma: no cover
            raise unittest.SkipTest("ShiftKioskTest not reachable: %s" % exc)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.cn.close()
        except Exception:
            pass

    def _one(self, sql):
        cur = self.cn.cursor()
        cur.execute(sql)
        return cur.fetchone()

    def test_summer_and_winter_offset_are_right(self):
        summer, winter = self._one(
            "SELECT CONVERT(varchar(19), CAST('2026-07-15T12:00:00' AS datetime2)"
            "       AT TIME ZONE 'UTC' AT TIME ZONE 'W. Europe Standard Time', 120),"
            "       CONVERT(varchar(19), CAST('2026-01-15T12:00:00' AS datetime2)"
            "       AT TIME ZONE 'UTC' AT TIME ZONE 'W. Europe Standard Time', 120)")
        self.assertEqual(summer, "2026-07-15 14:00:00")   # CEST = UTC+2
        self.assertEqual(winter, "2026-01-15 13:00:00")   # CET  = UTC+1

    def test_berlin_day_differs_from_utc_day_after_midnight(self):
        """00:00-02:00 Berlin is still the previous UTC day: the old 'today'
        filters selected the wrong day exactly then."""
        utc_day, berlin_day = self._one(
            "SELECT CONVERT(varchar(10), CAST(CAST('2026-10-11T22:30:00' AS datetime2) AS DATE), 120),"
            "       CONVERT(varchar(10), CAST(CAST('2026-10-11T22:30:00' AS datetime2)"
            "       AT TIME ZONE 'UTC' AT TIME ZONE 'W. Europe Standard Time' AS DATE), 120)")
        self.assertEqual(utc_day, "2026-10-11")
        self.assertEqual(berlin_day, "2026-10-12")

    def test_no_negative_duration_when_views_are_fixed(self):
        cur = self.cn.cursor()
        cur.execute("SELECT COUNT(*) FROM vw_shift_summary WHERE duration_minutes < 0")
        negative = cur.fetchone()[0]
        cur.execute("SELECT OBJECT_DEFINITION(OBJECT_ID('vw_shift_summary'))")
        definition = cur.fetchone()[0] or ""
        if "AT TIME ZONE 'W. Europe Standard Time'" not in definition:
            self.skipTest("ShiftKioskTest still carries the pre-fix view: run "
                          "db/views/2026-10-12_timezone_apply.sql first")
        self.assertEqual(negative, 0,
                         "vw_shift_summary still returns negative durations")

    def test_stored_utc_instant_converts_to_a_berlin_wall_clock(self):
        """The storage stays UTC; the conversion yields a valid CET/CEST offset."""
        cur = self.cn.cursor()
        cur.execute("SELECT TOP 1 server_received, CAST(server_received AT TIME ZONE 'UTC' "
                    "AT TIME ZONE 'W. Europe Standard Time' AS datetime2) "
                    "FROM status_log ORDER BY id DESC")
        row = cur.fetchone()
        if not row or row[0] is None:
            self.skipTest("no status_log rows")
        utc, berlin = row[0], row[1]
        self.assertNotEqual(utc, berlin)
        self.assertIn((berlin - utc).total_seconds() / 60.0, (60.0, 120.0),
                      "Berlin offset must be +60 (CET) or +120 (CEST)")

    def test_open_shift_duration_matches_the_berlin_clock(self):
        cur = self.cn.cursor()
        cur.execute("""
            SELECT v.agent_username, v.agent_hostname, v.duration_minutes,
                   DATEDIFF(MINUTE, v.shift_start,
                            CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2))
              FROM vw_shift_summary v
             WHERE v.shift_end IS NULL AND v.shift_start IS NOT NULL
               AND v.work_date = CAST(CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC'
                                 AT TIME ZONE 'W. Europe Standard Time' AS datetime2) AS DATE)""")
        rows = cur.fetchall()
        if not rows:
            self.skipTest("no open shift right now")
        for username, host, reported, real in rows:
            self.assertGreaterEqual(reported, 0,
                                    "%s@%s reported a negative duration" % (username, host))
            self.assertLessEqual(abs(reported - real), 1,
                                 "%s@%s reported %s, real Berlin elapsed %s"
                                 % (username, host, reported, real))


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
