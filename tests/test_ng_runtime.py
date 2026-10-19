"""Focused offline regression tests; no server, database, installation or GUI."""

import ast
import json
import os
import re
import runpy
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "kiosk-ng"
sys.path.insert(0, str(CLIENT))
from kiosk_runtime import migrate_pending_queue, user_data_dir
import ngtransport


class NgRuntimeTests(unittest.TestCase):
    def test_one_command_package_installs_ng_before_removing_old_kiosk(self):
        bat = (CLIENT / "deploy" / "install_kiosk.bat").read_text()
        builder = (ROOT / "tools" / "build_kiosk_package.ps1").read_text(encoding="utf-8-sig")
        remover = (CLIENT / "remove_old_kiosk.ps1").read_text(encoding="utf-8")
        self.assertLess(bat.index('call "%NG_INSTALLER%"'), bat.index("remove_old_kiosk.ps1"))
        self.assertNotIn("Missing this computer's token", bat)
        for marker in ("legacy_fallback = false", "cleanup.json", "LegacyKeyFingerprints",
                       "Legacy key found in package file", "[switch] $NoEnroll"):
            self.assertIn(marker, builder)
        self.assertNotRegex(builder, r"pilot_host|verify_pilot|pilot\.json")
        self.assertIn("Prop $_ 'Execute'", remover)
        self.assertIn("-ine 'ShiftKioskNG'", remover)
        self.assertTrue(remover.isascii())
        self.assertTrue((CLIENT / "install_kiosk_ng.ps1").read_text(encoding="utf-8").isascii())

    def test_device_only_never_uses_direct_network_when_pipe_is_unavailable(self):
        with patch.object(ngtransport, "LEGACY_FALLBACK", False), \
             patch.object(ngtransport, "_broker_call", return_value=None), \
             patch.object(ngtransport.urllib.request, "urlopen") as network, \
             patch.object(ngtransport, "_log") as logger:
            self.assertEqual(ngtransport.send_status({"status": "ON_SHIFT"}), (False, False))
            self.assertFalse(ngtransport.health())
            self.assertEqual(ngtransport.agent_lookup(), (None, 0))
            self.assertIsNone(ngtransport.shift_status())
            self.assertIsNone(ngtransport.location_options(1))
            self.assertEqual(ngtransport.today_holiday(), (False, ""))
            self.assertEqual(ngtransport.diagnostics()["mode"], "device-only-unavailable")
            network.assert_not_called()
            self.assertTrue(any("refused direct" in call.args[0] for call in logger.call_args_list))

    def test_device_only_auth_failure_and_queue_results_preserved(self):
        for status in (401, 403, 503):
            with self.subTest(status=status), \
                 patch.object(ngtransport, "LEGACY_FALLBACK", False), \
                 patch.object(ngtransport, "_broker_call",
                              return_value={"ok": False, "status": status, "queued": True}), \
                 patch.object(ngtransport.urllib.request, "urlopen") as network:
                self.assertEqual(ngtransport.send_status({"status": "OFF"}), (False, True))
                network.assert_not_called()

    def test_upstream_device_only_and_default_retry_policy(self):
        tree = ast.parse((CLIENT / "broker.py").read_text(encoding="utf-8"))
        upstream = next(node for node in tree.body
                        if isinstance(node, ast.ClassDef) and node.name == "Upstream")
        namespace = {"Settings": object, "log": MagicMock(), "CLIENT_VERSION": "test"}
        exec(compile(ast.Module(body=[upstream], type_ignores=[]), "<Upstream>", "exec"), namespace)
        settings = SimpleNamespace(verify_tls=True, legacy_fallback=False, api_key="")
        broker = namespace["Upstream"](settings, {"device_id": "test", "device_token": "not-a-token"})
        for status in (401, 403):
            with patch.object(broker, "_once", return_value=(status, None)) as once:
                self.assertEqual(broker.call("POST", "/api/status"), (status, None, "device"))
                once.assert_called_once_with("POST", "/api/status", None, None, True)
        broker.device = {}
        with patch.object(broker, "_once") as once:
            self.assertEqual(broker.call("GET", "/health"), (0, None, "device-unavailable"))
            once.assert_not_called()
        settings.legacy_fallback = True
        broker.device = {"device_id": "test", "device_token": "not-a-token"}
        with patch.object(broker, "_once", side_effect=[(403, None), (200, {})]) as once:
            self.assertEqual(broker.call("POST", "/api/status"), (200, {}, "legacy"))
            self.assertEqual([call.args[-1] for call in once.call_args_list], [True, False])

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

    def test_auto_logout_deadline_uses_wall_clock_across_host_suspend(self):
        tree = ast.parse((CLIENT / "main_kiosk.py").read_text(encoding="utf-8"))
        wanted = {"_WallClockDeadline", "_cancel_auto_timer", "_start_auto_timer"}
        nodes = [node for node in tree.body
                 if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in wanted]
        self.assertEqual({node.name for node in nodes}, wanted)
        import threading
        from datetime import timedelta
        logs = []
        namespace = {"threading": threading, "datetime": datetime, "timedelta": timedelta,
                     "AUTO_LOGOUT_SECONDS": 11 * 3600, "AUTO_LOGOUT_POLL_SECONDS": 0.01,
                     "_auto_timer": None, "log": logs.append}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "<auto_timer>", "exec"), namespace)
        Deadline = namespace["_WallClockDeadline"]
        # BQT8Y: ON_SHIFT 21:53:59, host not executing 02:16-17:59, still open at 19:50.
        start = datetime(2026, 10, 3, 21, 53, 59)
        clock = {"now": datetime(2026, 10, 4, 2, 16, 7)}
        fired = threading.Event()
        timer = Deadline(start + timedelta(hours=11), fired.set, poll_seconds=0.01,
                         now=lambda: clock["now"])
        timer.start()
        self.assertFalse(fired.wait(0.1))
        clock["now"] = datetime(2026, 10, 4, 17, 59, 22)  # resume: wall clock jumped
        self.assertTrue(fired.wait(2))
        timer.join(2)
        self.assertFalse(timer.is_alive())
        cancelled = threading.Event()
        timer = Deadline(datetime.now() + timedelta(hours=1), cancelled.set, poll_seconds=0.01)
        timer.start(); timer.cancel(); timer.join(2)
        self.assertFalse(cancelled.is_set())
        immediate = threading.Event()
        namespace["_start_auto_timer"](immediate.set, shift_start=datetime.now() - timedelta(hours=12))
        self.assertTrue(immediate.wait(2))
        self.assertIn("deadline=", logs[-1])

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

    def test_agent_lookup_distinguishes_not_found_from_server_error(self):
        # Found via broker.
        with patch.object(ngtransport, "_broker_call",
                          return_value={"ok": True, "status": 200,
                                        "body": {"agent_id": 42}}), \
             patch.object(ngtransport, "_direct") as direct:
            self.assertEqual(ngtransport.agent_lookup("G23290"), (42, 200))
            direct.assert_not_called()
        # Not in agents table (HTTP 404) via broker.
        with patch.object(ngtransport, "_broker_call",
                          return_value={"ok": False, "status": 404}), \
             patch.object(ngtransport, "_direct") as direct:
            self.assertEqual(ngtransport.agent_lookup("G23290"), (None, 404))
            direct.assert_not_called()
        # Upstream unreachable (status 0) via broker.
        with patch.object(ngtransport, "_broker_call",
                          return_value={"ok": False, "status": 0}), \
             patch.object(ngtransport, "_direct") as direct:
            self.assertEqual(ngtransport.agent_lookup("G23290"), (None, 0))
            direct.assert_not_called()
        # Broker unreachable -> legacy direct returns 404.
        with patch.object(ngtransport, "_broker_call", return_value=None), \
             patch.object(ngtransport, "_direct", return_value=(404, None)):
            self.assertEqual(ngtransport.agent_lookup("G23290"), (None, 404))
        # Broker unreachable -> legacy direct connection error.
        with patch.object(ngtransport, "_broker_call", return_value=None), \
             patch.object(ngtransport, "_direct", return_value=(0, "connection refused")):
            self.assertEqual(ngtransport.agent_lookup("G23290"), (None, 0))

    def test_resolve_agent_identity_maps_status_to_result(self):
        tree = ast.parse((CLIENT / "main_kiosk.py").read_text(encoding="utf-8"))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef)
                        and node.name == "_resolve_agent_identity")
        logs = []

        def run(return_value=None, side_effect=None):
            ngt = MagicMock()
            ngt.agent_lookup = MagicMock(return_value=return_value,
                                         side_effect=side_effect)
            namespace = {"NGT": ngt, "USERNAME": "G23290",
                         "log": logs.append, "_agent_id": None}
            exec(compile(ast.Module(body=[function], type_ignores=[]),
                         "<resolve_identity>", "exec"), namespace)
            return namespace

        ns = run(return_value=(42, 200))
        self.assertEqual(ns["_resolve_agent_identity"](), "ok")
        self.assertEqual(ns["_agent_id"], 42)

        ns = run(return_value=(None, 404))
        self.assertEqual(ns["_resolve_agent_identity"](), "not_found")
        self.assertIsNone(ns["_agent_id"])

        ns = run(return_value=(None, 0))
        self.assertEqual(ns["_resolve_agent_identity"](), "error")
        self.assertIsNone(ns["_agent_id"])

        ns = run(return_value=(None, 500))
        self.assertEqual(ns["_resolve_agent_identity"](), "error")

        ns = run(side_effect=Exception("boom"))
        self.assertEqual(ns["_resolve_agent_identity"](), "error")
        self.assertTrue(any("Identity resolution error" in m for m in logs))

    def test_loc_error_strings_are_separated(self):
        tree = ast.parse((CLIENT / "main_kiosk.py").read_text(encoding="utf-8"))
        strings = next(node for node in tree.body
                       if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "STRINGS"
                               for t in node.targets))
        STRINGS = ast.literal_eval(strings.value)
        self.assertEqual(
            STRINGS["de"]["loc_error_unknown"],
            "Ihr Benutzer {kid} ist nicht im Kiosk-System hinterlegt. Bitte wenden Sie sich an Ihren Vorgesetzten.")
        self.assertEqual(
            STRINGS["de"]["loc_error_conn"],
            "Das System ist gerade nicht erreichbar. Bitte in einigen Minuten erneut versuchen.")
        self.assertEqual(
            STRINGS["en"]["loc_error_unknown"],
            "Your user {kid} is not registered in the kiosk system. Please contact your supervisor.")
        self.assertEqual(
            STRINGS["en"]["loc_error_conn"],
            "The system is currently unavailable. Please try again in a few minutes.")
        # The old single message must no longer be reachable in either language.
        for lang in ("de", "en"):
            self.assertNotIn("Dieser Computer ist nicht im System registriert",
                             STRINGS[lang]["loc_error_unknown"])
            self.assertNotIn("This computer is not registered in the system",
                             STRINGS[lang]["loc_error_unknown"])

    def test_work_location_dialog_shows_correct_error_for_each_case(self):
        tree = ast.parse((CLIENT / "main_kiosk.py").read_text(encoding="utf-8"))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef)
                        and node.name == "_ask_work_location_v2")
        strings = next(node for node in tree.body
                       if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "STRINGS"
                               for t in node.targets))
        STRINGS = ast.literal_eval(strings.value)

        def run(last_results):
            messagebox = MagicMock()
            namespace = {
                "NGT": ngtransport,
                "USERNAME": "G23290",
                "parent": "parent",
                "messagebox": messagebox,
                "t": lambda key: STRINGS["de"].get(key, f"[{key}]"),
                "log": MagicMock(),
                "time": MagicMock(),
                "_agent_id": None,
                "_resolve_agent_identity": MagicMock(side_effect=last_results),
            }
            exec(compile(ast.Module(body=[function], type_ignores=[]),
                         "<ask_work_location_v2>", "exec"), namespace)
            return namespace["_ask_work_location_v2"]("parent"), messagebox

        # Case (a): agent not in the agents table.
        result, messagebox = run(["not_found"])
        self.assertEqual(result, (None, None))
        self.assertEqual(messagebox.showerror.call_args.args[0], "Anmeldefehler")
        self.assertEqual(
            messagebox.showerror.call_args.args[1],
            "Ihr Benutzer G23290 ist nicht im Kiosk-System hinterlegt. Bitte wenden Sie sich an Ihren Vorgesetzten.")

        # Case (b): server/Pulse unreachable (identity lookup keeps failing).
        result, messagebox = run(["error", "error", "error"])
        self.assertEqual(result, (None, None))
        self.assertEqual(messagebox.showerror.call_args.args[0], "Anmeldefehler")
        self.assertEqual(
            messagebox.showerror.call_args.args[1],
            "Das System ist gerade nicht erreichbar. Bitte in einigen Minuten erneut versuchen.")


if __name__ == "__main__":
    unittest.main()
