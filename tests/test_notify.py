import os
import unittest
from datetime import datetime
from unittest import mock

import notify


class NotifyTest(unittest.TestCase):
    def test_nothing_to_say(self):
        self.assertIsNone(notify.message())

    def test_resigned(self):
        title, body = notify.message(resigned=[("Athena", datetime(2026, 11, 17))])
        self.assertEqual(title, "Marsign: apps re-signed")
        self.assertEqual(body, "Re-signed Athena (until 17/11).")

    def test_failure_wins_title_and_keeps_successes(self):
        title, body = notify.message(resigned=[("Athena", datetime(2026, 11, 17))], failed=["Familiar: boom"])
        self.assertEqual(title, "Marsign: re-sign failed")
        self.assertEqual(body.splitlines(), ["Familiar: boom", "Run marsign.py refresh on ares to see the details and try again.", "Re-signed Athena (until 17/11)."])

    def test_unreachable(self):
        title, body = notify.message(unreachable=[("Familiar", "until 22/11, 1.5 days left")])
        self.assertEqual(title, "Marsign: iPhone not reachable")
        self.assertIn("Familiar (until 22/11, 1.5 days left)", body)

    def test_unreachable_close_to_expiry_says_how_to_re_sign_away(self):
        title, body = notify.message(unreachable=[("Familiar", "until 22/11, 1.5 days left")], days_left=1.5)
        self.assertEqual(title, "Marsign: apps stop opening soon")
        self.assertIn("marsbook over USB", body)

    def test_unreachable_with_time_left_is_not_urgent(self):
        title, _ = notify.message(unreachable=[("Familiar", "until 25/11, 4.0 days left")], days_left=4)
        self.assertEqual(title, "Marsign: iPhone not reachable")

    def test_names_the_device_once_there_are_several(self):
        title, body = notify.message(unreachable=[("Familiar", "until 22/11, 1.5 days left")], days_left=1.5,
                                     device="giuliana")
        self.assertEqual(title, "Marsign (giuliana): apps stop opening soon")
        self.assertIn("Couldn't reach giuliana's iPhone", body)
        self.assertIn("marsign.py refresh --device giuliana", body)

    def test_send_without_webhook_does_nothing(self):
        with mock.patch.dict(os.environ, {"MARSIGN_HA_WEBHOOK": ""}), mock.patch("requests.post") as post:
            self.assertFalse(notify.send("t", "m"))
            post.assert_not_called()

    def test_send_posts_json(self):
        with mock.patch.dict(os.environ, {"MARSIGN_HA_WEBHOOK": "http://ha/api/webhook/x"}), \
                mock.patch("requests.post") as post:
            self.assertTrue(notify.send("t", "m"))
            post.assert_called_once_with("http://ha/api/webhook/x", json={"title": "t", "message": "m"}, timeout=15)


if __name__ == "__main__":
    unittest.main()
