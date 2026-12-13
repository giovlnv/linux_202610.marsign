import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import marsign
from apple import account


class UninstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"MARSIGN_DATA": self.tmp.name})
        self.env.start()
        self.home = mock.patch("registry.get_home_folder", return_value=Path(self.tmp.name))
        self.home.start()

    def tearDown(self):
        self.home.stop()
        self.env.stop()
        self.tmp.cleanup()

    def run_uninstall(self, yes=False, tty=False, answer=""):
        args = Namespace(bundle_id="com.x.app", yes=yes, udid=None, device="mars")
        with mock.patch("sys.stdin", io.StringIO(answer)), mock.patch("sys.stdin.isatty", return_value=tty), \
                mock.patch("builtins.input", return_value=answer), mock.patch("device.connect") as connect:
            try:
                asyncio.run(marsign.cmd_uninstall(args))
            except SystemExit as e:
                return str(e), connect
        return None, connect

    def test_without_terminal_needs_yes(self):
        message, connect = self.run_uninstall()
        self.assertIn("--yes", message)
        connect.assert_not_called()

    def test_declined_keeps_the_app(self):
        message, connect = self.run_uninstall(tty=True, answer="n")
        self.assertEqual(message, "Not removed")
        connect.assert_not_called()


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"MARSIGN_DATA": self.tmp.name, "MARSIGN_HA_WEBHOOK": ""})
        self.env.start()
        self.home = mock.patch("registry.get_home_folder", return_value=Path(self.tmp.name))
        self.home.start()

    def tearDown(self):
        self.home.stop()
        self.env.stop()
        self.tmp.cleanup()

    def save_apps(self, device="mars", **days_left):
        now = datetime.now(timezone.utc)
        apps = {f"com.x.{name.lower()}": {"name": name, "version": "1.0", "ipa": "ipas/x.ipa",
                                           "expires": (now + timedelta(days=d, hours=1)).isoformat()}
                for name, d in days_left.items()}
        path = Path(self.tmp.name) / "devices.json"
        devices = json.loads(path.read_text()) if path.exists() else {}
        devices[device] = {"udid": f"udid-{device}", "host": None, "apps": apps}
        path.write_text(json.dumps(devices))

    def output(self, command, args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("device.connect") as connect, \
                mock.patch("requests.post") as post:
            asyncio.run(command(args))
        connect.assert_not_called()
        post.assert_not_called()
        return out.getvalue().splitlines()

    def test_columns_line_up(self):
        lines = marsign.columns([["Familiar", "1.0", "com.a"], ["Athena", "12.3", "com.b"]])
        self.assertEqual(lines, ["Familiar  1.0   com.a", "Athena    12.3  com.b"])
        self.assertEqual(marsign.columns([]), [])

    def test_status_columns_line_up(self):
        self.save_apps(Familiar=5, Athena=3)
        lines = self.output(marsign.cmd_status, Namespace(device=None))
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0].index("until"), lines[1].index("until"))
        self.assertEqual(lines[0].index("com.x."), lines[1].index("com.x."))

    def test_refresh_nothing_due_singular_day(self):
        self.save_apps(Athena=3)
        lines = self.output(marsign.cmd_refresh, Namespace(force=False, days=1.0, udid=None, device=None))
        self.assertTrue(lines[-1].endswith("re-signed at 1 day or less"), lines[-1])
        self.assertNotIn("mars", "".join(lines))

    def test_status_names_devices_once_there_are_two(self):
        self.save_apps(Familiar=5)
        self.save_apps(device="giuliana", Familiar=2)
        lines = self.output(marsign.cmd_status, Namespace(device=None))
        self.assertEqual([l.split()[0] for l in lines], ["mars:", "giuliana:"])
        self.assertEqual(self.output(marsign.cmd_status, Namespace(device="giuliana"))[0].split()[0], "giuliana:")

    def test_refresh_walks_every_device_and_reports_the_unreachable_one(self):
        import device
        self.save_apps(Familiar=1)
        self.save_apps(device="giuliana", Familiar=1)
        reached = []

        @contextlib.asynccontextmanager
        async def connect(udid, host):
            if udid == "udid-giuliana":
                raise device.DeviceNotFound("iPhone not found on Wi-Fi.")
            reached.append(udid)
            yield mock.Mock(get_value=mock.AsyncMock(return_value=udid))

        async def sign_and_push(dev, ipa, name):
            return {"expires": datetime.now(timezone.utc) + timedelta(days=7)}

        Path(self.tmp.name, "ipas").mkdir()
        Path(self.tmp.name, "ipas", "x.ipa").write_bytes(b"ipa")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("device.connect", connect), \
                mock.patch("marsign.sign_and_push", sign_and_push), mock.patch("notify.send") as send, \
                mock.patch.dict(os.environ, {"MARSIGN_HA_WEBHOOK": "http://ha"}):
            with self.assertRaises(SystemExit) as exit:
                asyncio.run(marsign.cmd_refresh(Namespace(force=False, days=3.0, udid=None, device=None)))
        self.assertEqual(reached, ["udid-mars"])
        self.assertIn("giuliana: iPhone not found", str(exit.exception.code))
        titles = [c.args[0] for c in send.call_args_list]
        self.assertEqual(titles, ["Marsign (mars): apps re-signed", "Marsign (giuliana): apps stop opening soon"])
        self.assertIn("giuliana's iPhone", send.call_args_list[1].args[1])

    def test_unknown_device_is_named(self):
        self.save_apps(Familiar=5)
        with self.assertRaises(SystemExit) as exit:
            asyncio.run(marsign.cmd_status(Namespace(device="giulana")))
        self.assertIn("Known: mars", str(exit.exception.code))

    def test_help_uses_the_script_name_and_puts_everyday_commands_first(self):
        parser = marsign.build_parser()
        self.assertEqual(parser.prog, "marsign.py")
        commands = list(parser._subparsers._group_actions[0].choices)
        self.assertEqual(commands[:4], ["login", "install", "status", "refresh"])
        self.assertEqual(len(commands), 17)

    def test_cancelled_prompt_exits_quietly(self):
        err = io.StringIO()
        with mock.patch("sys.argv", ["marsign.py", "status"]), \
                mock.patch("marsign.cmd_status", side_effect=EOFError), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as exit:
                marsign.main()
        self.assertEqual(exit.exception.code, 130)
        self.assertEqual(err.getvalue().strip(), "Cancelled")

    def test_runtime_errors_read_plainly(self):
        with mock.patch("sys.argv", ["marsign.py", "setup"]), \
                mock.patch("marsign.cmd_setup", side_effect=RuntimeError("zsign failed: bad p12")):
            with self.assertRaises(SystemExit) as exit:
                marsign.main()
        self.assertEqual(exit.exception.code, "\nzsign failed: bad p12")


class CodeTest(unittest.TestCase):
    def test_codes_accept_spaces_and_dashes(self):
        for typed in ("123456", " 123 456 ", "123-456"):
            self.assertEqual(account._clean_code(typed), "123456")
        self.assertEqual(account._clean_code("sms"), "sms")
        self.assertEqual(account._clean_code(""), "")


if __name__ == "__main__":
    unittest.main()
