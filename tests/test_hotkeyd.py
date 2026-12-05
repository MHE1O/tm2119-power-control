import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("tm2119_hotkeyd", ROOT / "power/tm2119_hotkeyd.py")
hotkeyd = importlib.util.module_from_spec(SPEC)
sys.modules["tm2119_hotkeyd"] = hotkeyd
SPEC.loader.exec_module(hotkeyd)


class HotkeyMonitorTests(unittest.TestCase):
    def setUp(self):
        self.setter = Mock()
        self.osd = Mock()
        self.monitor = hotkeyd.HotkeyMonitor(0, self.setter, self.osd)
        self.monitor.check_boost = Mock()

    def test_maps_firmware_modes_to_ppd_profiles_and_osd(self):
        for value, profile in ((1, "balanced"), (2, "power-saver"), (3, "performance")):
            with self.subTest(value=value):
                self.monitor.last_value = None
                self.monitor.process_value(value)
                self.setter.assert_called_once_with(profile)
                self.osd.assert_called_once_with(profile)
                self.setter.reset_mock()
                self.osd.reset_mock()

    def test_unchanged_mode_does_not_reapply_profile(self):
        self.monitor.process_value(1)
        self.setter.reset_mock()
        self.monitor.process_value(1)
        self.setter.assert_not_called()

    def test_unknown_mode_is_not_sent_to_gnome(self):
        self.monitor.process_value(0)
        self.setter.assert_not_called()

    def test_opens_physical_memory_read_only(self):
        with patch("tm2119_hotkeyd.os.open", return_value=42), \
                patch("tm2119_hotkeyd.HotkeyMonitor.run", side_effect=KeyboardInterrupt), \
                patch("tm2119_hotkeyd.os.close"), \
                patch("sys.argv", ["tm2119-hotkeyd"]):
            with self.assertRaises(KeyboardInterrupt):
                hotkeyd.main()
            hotkeyd.os.open.assert_called_once_with("/dev/mem", os.O_RDONLY)

    def test_service_does_not_write_power_controls(self):
        service = (ROOT / "systemd/tm2119-hotkeyd.service").read_text()
        source = (ROOT / "power/tm2119_hotkeyd.py").read_text()
        self.assertIn("Requires=tuned-ppd.service", service)
        self.assertNotRegex(source, r">[^\n]*(?:boost|platform_profile)")

    def test_service_sandbox_preserves_gnome_session_bus_access(self):
        service = (ROOT / "systemd/tm2119-hotkeyd.service").read_text()
        self.assertIn("ProtectHome=read-only", service)
        self.assertNotRegex(service, r"(?m)^ProtectHome=true$")


if __name__ == "__main__":
    unittest.main()
