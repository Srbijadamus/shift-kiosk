"""One offline regression for attendance identity joins; no server or live DB."""

import ast
import re
import sqlite3
import unittest
from pathlib import Path


class AttendanceIdentityTests(unittest.TestCase):
    def test_alias_off_and_reopened_shift_have_one_current_row(self):
        source = Path(__file__).resolve().parents[1] / "server" / "server.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "db_get_attendance"
        )
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE agents (
                id INTEGER, full_name TEXT, team_leader TEXT, windows_username TEXT,
                employee_id TEXT, location TEXT, active INTEGER
            );
            CREATE TABLE status_log (
                id INTEGER, agent_id INTEGER, agent_username TEXT, status TEXT,
                agent_timestamp TEXT, note TEXT, emergency_acked INTEGER,
                emergency_acked_by TEXT, work_location TEXT
            );
            CREATE TABLE vw_shift_summary (
                agent_username TEXT, agent_hostname TEXT, work_date TEXT, duration_minutes INTEGER
            );
            INSERT INTO agents VALUES
                (1, 'Agent', 'TL', 'S69307', 'E1', 'Virtueller WIC-Support', 1),
                (2, 'No events', 'Other', 'S2', 'E2', 'Location', 1);
            INSERT INTO status_log VALUES
                (1, NULL, 'S69307', 'ON_SHIFT', '2026-10-03 11:33:37', '', 0, NULL, ''),
                (2, 1, 'DOMAIN\\S69307', 'OFF', '2026-10-03 21:07:00', '', 0, NULL, '');
            INSERT INTO vw_shift_summary VALUES
                ('S69307', 'DESKTOP-1302198', '2026-10-03', 573),
                ('S69307', 'CPCS69307-BQT8Y', '2026-10-03', 7);
        """)

        class Connection:
            def cursor(self):
                return self

            def execute(self, query, *parameters):
                # Only adapt dialect functions; execute the production query's joins.
                query = re.sub(r"CAST\(([^()]*) AS DATE\)", r"date(\1)", query)
                query = query.replace("ISNULL(", "IFNULL(")
                self.rows = db.execute(query, parameters).fetchall()

            def close(self):
                pass

        namespace = {
            "get_conn": Connection,
            "_rows": lambda cursor: [dict(row) for row in cursor.rows],
        }
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
        attendance = namespace["db_get_attendance"]
        rows = attendance("2026-10-03")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["attendance_status"], "NOT_CHECKED_IN")
        agent = rows[1]
        self.assertEqual(agent["attendance_status"], "DONE")
        self.assertEqual(agent["status_log_id"], 2)
        self.assertEqual(agent["checkin_time"], "2026-10-03 11:33:37")
        self.assertEqual(agent["checkout_time"], "2026-10-03 21:07:00")
        self.assertEqual(agent["minutes_on_shift"], 580)

        db.execute("INSERT INTO status_log VALUES (3,1,'S69307','ON_SHIFT','2026-10-03 21:08:00','',0,NULL,'')")
        rows = attendance("2026-10-03", "TL")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["attendance_status"], "ACTIVE")
        self.assertEqual(rows[0]["checkout_time"], "2026-10-03 21:07:00")
        db.execute("INSERT INTO status_log VALUES (4,1,'DOMAIN\\S69307','OFF','2026-10-03 21:10:00','',0,NULL,'')")
        rows = attendance("2026-10-03", "TL")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["attendance_status"], "DONE")
        self.assertEqual(rows[0]["status_log_id"], 4)


if __name__ == "__main__":
    unittest.main()
