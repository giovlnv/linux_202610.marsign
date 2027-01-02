import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import device


class ImportPairingTest(unittest.TestCase):
    def test_copies_the_record_and_returns_its_udid(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as home, \
                mock.patch("device.get_home_folder", return_value=Path(home)):
            record = Path(src) / "remote_0000-ABC.plist"
            record.write_bytes(b"plist")
            target, udid = device.import_pairing(record)
            self.assertEqual(udid, "0000-ABC")
            self.assertEqual(target, Path(home) / "remote_0000-ABC.plist")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_rejects_other_files(self):
        with self.assertRaises(ValueError):
            device.import_pairing("/tmp/notes.plist")


class PairWifiTest(unittest.TestCase):
    def test_skips_phones_that_belong_to_another_device(self):
        plugged = [mock.Mock(is_usb=True, serial="MARS")]
        with mock.patch("device.usb_devices", mock.AsyncMock(return_value=plugged)), \
                mock.patch("device.create_using_usbmux") as lockdown:
            with self.assertRaises(device.DeviceNotFound):
                asyncio.run(device.pair_wifi(others=["MARS"]))
        lockdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()
