"""Focused offline regression tests; no server, database, installation or GUI."""

import ast
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "kiosk-ng"
sys.path.insert(0, str(CLIENT))
from kiosk_runtime import migrate_pending_queue, user_data_dir
import ngtransport


class NgRuntimeTests(unittest.TestCase):
    def test_pipe_retry_and_missing_fallback_without_network(self):
        clock = [0.0]
        def sleep(seconds):
            clock[0] += seconds
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"ok":true,"status":200,"via":"device"}\n'
        busy = OSError("busy")
        busy.winerror = 231
        with patch.object(ngtransport.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(ngtransport.time, "sleep", side_effect=sleep), \
             patch.object(ngtransport, "_log") as logger, \
             patch.object(ngtransport, "_direct", return_value=(200, {})) as direct, \
             patch.object(ngtransport, "_open_broker_pipe",
                          side_effect=[busy, FileNotFoundError(), response]) as opening:
            self.assertEqual(ngtransport.send_status({"status": "ON_SHIFT"}), (True, False))
            direct.assert_not_called()
            self.assertEqual(opening.call_count, 3)
            self.assertTrue(any("pipe busy/retry" in c.args[0] for c in logger.call_args_list))
            self.assertTrue(any("pipe missing/retry" in c.args[0] for c in logger.call_args_list))
        clock[0] = 0.0
        with patch.object(ngtransport.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(ngtransport.time, "sleep", side_effect=sleep), \
             patch.object(ngtransport, "_log"), \
             patch.object(ngtransport, "_direct", return_value=(200, {})) as direct, \
             patch.object(ngtransport, "_open_broker_pipe", side_effect=FileNotFoundError()):
            self.assertEqual(ngtransport.send_status({"status": "PAUSE"}), (True, False))
            self.assertAlmostEqual(clock[0], 3.0)
            self.assertEqual(direct.call_args.kwargs["body"]["client_version"], "3.0.0-ng")
        # No 30-second negative cache survives a transient failure.
        with patch.object(ngtransport, "_open_broker_pipe", return_value=response), \
             patch.object(ngtransport, "_direct") as direct, \
             patch.object(ngtransport, "_log"):
            self.assertEqual(ngtransport.send_status({"status": "OFF"}), (True, False))
            direct.assert_not_called()
        response.read.return_value = b""
        with patch.object(ngtransport, "_open_broker_pipe", return_value=response), \
             patch.object(ngtransport, "_direct") as direct, \
             patch.object(ngtransport, "_log") as logger:
            self.assertEqual(ngtransport.send_status({"status": "OFF"}), (False, False))
            direct.assert_not_called()
            self.assertTrue(any("broker error" in c.args[0] for c in logger.call_args_list))

    def test_shift_status_keeps_first_day_start_as_naive_local_time(self):
        tree = ast.parse((CLIENT / "main_kiosk.py").read_text(encoding="utf-8"))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef) and node.name == "get_shift_status")
        payload = {"open": True, "status": "ON_SHIFT",
                   "shift_start": "2026-10-03 11:33:37.952512"}
        with patch.object(ngtransport, "shift_status", return_value=payload):
            namespace = {"datetime": datetime, "NGT": ngtransport,
                         "USERNAME": "test-only", "log": lambda message: self.fail(message)}
            exec(compile(ast.Module(body=[function], type_ignores=[]), "<get_shift_status>", "exec"),
                 namespace)
            result = namespace["get_shift_status"]()
        self.assertEqual(result["shift_start"], datetime(2026, 10, 3, 11, 33, 37, 952512))
        self.assertIsNone(result["shift_start"].tzinfo)
        self.assertEqual((datetime(2026, 10, 3, 14, 20, 37, 952512)
                          - result["shift_start"]).total_seconds(), 167 * 60)
        self.assertTrue(result["open"])
        self.assertEqual(result["status"], "ON_SHIFT")

    def test_new_transport_diagnostics_preserve_delivery_results_without_network(self):
        with patch.object(ngtransport, "_broker_call", return_value=None), \
             patch.object(ngtransport, "_direct", return_value=(200, {"success": True})), \
             patch.object(ngtransport, "_log") as logger:
            self.assertEqual(ngtransport.send_status({"status": "OFF"}), (True, False))
            self.assertIn("legacy-direct", logger.call_args.args[0])
        with patch.object(ngtransport, "_broker_call",
                          return_value={"ok": True, "status": 200, "via": "legacy"}), \
             patch.object(ngtransport, "_direct") as direct, \
             patch.object(ngtransport, "_log") as logger:
            self.assertEqual(ngtransport.send_status({"status": "OFF"}), (True, False))
            direct.assert_not_called()
            self.assertIn("via=legacy", logger.call_args.args[0])

    def test_installer_and_builder_manifests_include_every_new_helper(self):
        installer = (CLIENT / "install_kiosk_ng.ps1").read_text()
        builder = (ROOT / "tools" / "build_kiosk_package.ps1").read_text()
        def manifest(source):
            block = re.search(r"\$files = @\((.*?)\)", source, re.S).group(1)
            return set(re.findall(r"'([^']+)'", block))
        installed = manifest(installer)
        packaged = manifest(builder)
        self.assertTrue(installed <= packaged)
        for file in packaged:
            self.assertTrue((CLIENT / file).is_file(), file)
        self.assertTrue({"kiosk_runtime.py", "kiosk_selfcheck.py"} <= installed)
        self.assertIn("-GroupId 'S-1-5-32-545' -RunLevel Limited", installer)
        self.assertIn("$acl.SetAccessRuleProtection($true, $false)", installer)
        self.assertLess(installer.index("Set-Acl -LiteralPath $token -AclObject $tokenAcl"),
                        installer.index("Copy-Item -LiteralPath $TokenPath -Destination $token"))
        self.assertNotIn("pip install", (CLIENT / "deploy" / "install_kiosk.bat").read_text())

    def test_pending_queue_migration_is_per_user_and_once_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            legacy = Path(temporary) / "legacy.json"
            target = Path(temporary) / "user.json"
            own = {"agent_username": "Test.User", "status": "OFF"}
            legacy.write_text(json.dumps([own, {"agent_username": "other", "status": "ON_SHIFT"}]))
            self.assertEqual(migrate_pending_queue(legacy, target, "test.user"), 1)
            self.assertEqual(json.loads(target.read_text()), [own])
            self.assertTrue(legacy.exists())
            self.assertEqual(migrate_pending_queue(legacy, target, "test.user"), 0)

    def test_log_and_queue_outside_code_directory_without_vendor_imports(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"LOCALAPPDATA": temporary}):
                data = user_data_dir()
                self.assertEqual(data, Path(temporary) / "ShiftKioskNG")
                for name in ("kiosk.log", "pending_queue.json"):
                    (data / name).write_text("test-only", encoding="utf-8")
        source = (CLIENT / "main_kiosk.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = [alias.name for node in ast.walk(tree)
                   if isinstance(node, ast.Import) for alias in node.names]
        self.assertNotIn("requests", imports)
        self.assertNotIn("urllib3", imports)
        self.assertNotIn("_VENDOR_DIR", source)
        self.assertIn("NGT.set_logger(log)", source)
        self.assertIn('"client_version": NGT.CLIENT_VERSION', source)
        self.assertIn("ShiftKioskNGMutex_v3", source)


if __name__ == "__main__":
    unittest.main()
