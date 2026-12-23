import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

import keyring

import marsign
from apple import account, load_env


class LoginTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"MARSIGN_DATA": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_env_file_fills_unset_variables_only(self):
        path = Path(self.tmp.name) / "env"
        path.write_text("# comment\nMARSIGN_T_A=https://a\nMARSIGN_T_B='b'\nMARSIGN_T_EMPTY=\nMARSIGN_T_SET=file\n")
        with mock.patch.dict(os.environ, {"MARSIGN_T_SET": "shell"}):
            load_env()
            self.assertEqual(os.environ["MARSIGN_T_A"], "https://a")
            self.assertEqual(os.environ["MARSIGN_T_B"], "b")
            self.assertEqual(os.environ["MARSIGN_T_SET"], "shell")
            self.assertNotIn("MARSIGN_T_EMPTY", os.environ)
        for key in ("MARSIGN_T_A", "MARSIGN_T_B"):
            os.environ.pop(key, None)

    def test_keyring_failure_keeps_the_session(self):
        out = io.StringIO()
        with mock.patch.object(account, "_srp_login", return_value=({"adsid": "a"}, None)), \
                mock.patch.object(account, "_app_token", return_value=("t", 1)), \
                mock.patch("keyring.set_password", side_effect=keyring.errors.NoKeyringError("none")), \
                contextlib.redirect_stdout(out):
            s = account.login("me@x.com", "pw", lambda _: "", save_password=True)
        self.assertEqual(s["email"], "me@x.com")
        self.assertEqual(json.loads(account._session_file().read_text())["email"], "me@x.com")
        self.assertIn("Password not saved", out.getvalue())

    def test_login_reuses_the_saved_email(self):
        account._session_file().write_text(json.dumps({"email": "me@x.com"}))
        args = Namespace(email=None, no_save=True)
        with mock.patch("getpass.getpass", return_value="pw"), \
                mock.patch.object(account, "login", return_value={"email": "me@x.com"}) as login, \
                mock.patch("apple.portal.team", return_value="T"), \
                mock.patch("builtins.input", side_effect=AssertionError("asked for the email")), \
                contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(marsign.cmd_login(args))
        self.assertEqual(login.call_args.args[0], "me@x.com")

    def test_login_asks_for_the_email_without_a_session(self):
        args = Namespace(email=None, no_save=True)
        with mock.patch("getpass.getpass", return_value="pw"), \
                mock.patch.object(account, "login", return_value={"email": "new@x.com"}) as login, \
                mock.patch("apple.portal.team", return_value="T"), \
                mock.patch("builtins.input", return_value="new@x.com"), \
                contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(marsign.cmd_login(args))
        self.assertEqual(login.call_args.args[0], "new@x.com")


if __name__ == "__main__":
    unittest.main()
