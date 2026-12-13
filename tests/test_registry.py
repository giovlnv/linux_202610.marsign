import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import registry

OLD_APPS = {
    "com.giovlnv.calliope.TEAM": {"name": "Familiar", "version": "1.2", "ipa": "ipas/com.giovlnv.calliope.ipa",
                                  "expires": "2026-12-19T03:00:00+00:00"},
    "com.giovlnv.argus.TEAM": {"name": "Athena", "version": "3.0", "ipa": "ipas/com.giovlnv.argus.ipa",
                               "expires": "2026-12-18T03:00:00+00:00"},
}


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.home = Path(self.tmp.name) / "pymobiledevice3"
        self.home.mkdir()
        self.patches = [mock.patch.dict(os.environ, {"MARSIGN_DATA": str(self.data)}),
                        mock.patch("registry.get_home_folder", return_value=self.home)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def old_install(self):
        self.data.mkdir()
        (self.data / "apps.json").write_text(json.dumps(OLD_APPS))
        (self.data / "pairing-host").write_text("mars-marsbook\n")
        (self.home / "remote_00008101-001C68360A68001E.plist").write_bytes(b"record")

    def test_one_device_data_becomes_mars(self):
        self.old_install()
        devices = registry.load()
        self.assertEqual(devices, {"mars": {"udid": "00008101-001C68360A68001E", "host": "mars-marsbook",
                                            "apps": OLD_APPS}})
        self.assertEqual(json.loads((self.data / "devices.json").read_text()), devices)
        self.assertEqual(json.loads((self.data / "apps.json.pre-devices").read_text()), OLD_APPS)
        self.assertEqual((self.data / "pairing-host.pre-devices").read_text(), "mars-marsbook\n")
        self.assertFalse((self.data / "apps.json").exists())
        self.assertEqual(registry.load(), devices)

    def test_old_ipas_stay_where_they_are(self):
        self.old_install()
        entry = registry.apps("mars")["com.giovlnv.calliope.TEAM"]
        self.assertEqual(registry.ipa_path(entry), self.data / "ipas" / "com.giovlnv.calliope.ipa")

    def test_pairing_records_of_several_phones_leave_the_udid_unknown(self):
        self.old_install()
        (self.home / "remote_OTHER.plist").write_bytes(b"record")
        self.assertIsNone(registry.device("mars")["udid"])
        self.assertEqual(registry.apps("mars"), OLD_APPS)

    def test_fresh_machine_has_no_devices(self):
        self.assertEqual(registry.load(), {})
        self.assertFalse((self.data / "devices.json").exists())

    def test_each_device_keeps_its_own_build_of_the_same_app(self):
        expires = datetime(2026, 12, 19, tzinfo=timezone.utc)
        for name, content in (("mars", b"release"), ("giuliana", b"tester")):
            ipa = Path(self.tmp.name) / f"{name}.ipa"
            ipa.write_bytes(content)
            registry.record(name, ipa, {"bundle_id": "com.x", "name": "X", "version": name}, "com.x.TEAM", expires)
        for name, content in (("mars", b"release"), ("giuliana", b"tester")):
            entry = registry.apps(name)["com.x.TEAM"]
            self.assertEqual(entry["version"], name)
            self.assertEqual(entry["ipa"], f"ipas/{name}/com.x.ipa")
            self.assertEqual(registry.ipa_path(entry).read_bytes(), content)
        registry.forget("giuliana", "com.x.TEAM")
        self.assertEqual(registry.apps("giuliana"), {})
        self.assertIn("com.x.TEAM", registry.apps("mars"))

    def test_record_keeps_udid_host_and_other_apps(self):
        self.old_install()
        ipa = Path(self.tmp.name) / "app.ipa"
        ipa.write_bytes(b"ipa")
        registry.record("mars", ipa, {"bundle_id": "com.x", "name": "X", "version": "1"}, "com.x.TEAM",
                        datetime(2026, 12, 19, tzinfo=timezone.utc))
        mars = registry.device("mars")
        self.assertEqual((mars["udid"], mars["host"]), ("00008101-001C68360A68001E", "mars-marsbook"))
        self.assertEqual(set(mars["apps"]), set(OLD_APPS) | {"com.x.TEAM"})

    def test_a_phone_belongs_to_one_device(self):
        registry.update_device("mars", udid="AAA", host="ares")
        registry.update_device("giuliana", udid="BBB")
        with self.assertRaises(ValueError):
            registry.update_device("giuliana", udid="AAA")
        self.assertEqual(registry.device("giuliana"), {"udid": "BBB", "host": None, "apps": {}})
        registry.update_device("mars", host="mars-marsbook")
        self.assertEqual(registry.device("mars")["udid"], "AAA")
        self.assertEqual(registry.device("mars")["host"], "mars-marsbook")

    def test_moved_absolute_path_falls_back_to_data_folder(self):
        entry = {"ipa": "/home/someone/.local/share/Marsign/ipas/com.x.ipa"}
        self.assertEqual(registry.ipa_path(entry), self.data / "ipas" / "com.x.ipa")

    def test_days_left(self):
        now = datetime(2026, 11, 10, tzinfo=timezone.utc)
        entry = {"expires": (now + timedelta(days=2, hours=12)).isoformat()}
        self.assertAlmostEqual(registry.days_left(entry, now), 2.5)

    def test_describe_uses_date_and_days_left(self):
        now = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)
        expires = now + timedelta(days=1, hours=12)
        entry = {"expires": expires.isoformat()}
        until = f"{expires.astimezone():%d/%m}"
        self.assertEqual(registry.describe(entry, now), f"until {until}, 1.5 days left")

    def test_describe_expired(self):
        now = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)
        expires = now - timedelta(hours=10)
        entry = {"expires": expires.isoformat()}
        self.assertEqual(registry.describe(entry, now), f"expired on {expires.astimezone():%d/%m}")


if __name__ == "__main__":
    unittest.main()
