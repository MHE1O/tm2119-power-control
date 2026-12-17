import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.cli import main
from tm2119_power.system import SystemBackend


class CliTests(unittest.TestCase):
    @patch("tm2119_power.cli.SystemBackend")
    def test_set_uses_daemon_selection(self, backend_type):
        backend = backend_type.return_value

        self.assertEqual(main(["set", "balanced"]), 0)

        backend.select_profile.assert_called_once_with("balanced")
        backend.set_gnome_profile.assert_not_called()
        backend.apply_profile.assert_not_called()

    @patch("tm2119_power.cli.SystemBackend")
    def test_cycle_uses_daemon_selection(self, backend_type):
        backend = backend_type.return_value
        backend.get_stnm.return_value = 0x01

        self.assertEqual(main(["cycle"]), 0)

        backend.select_profile.assert_called_once_with("performance")
        backend.apply_profile.assert_not_called()

    @patch("tm2119_power.cli.SystemBackend")
    def test_status_delegates_to_backend(self, backend_type):
        backend = backend_type.return_value
        backend.status.return_value = "status output"

        self.assertEqual(main(["status"]), 0)

        backend.status.assert_called_once_with()

    @patch("tm2119_power.cli.SystemBackend")
    def test_set_propagates_daemon_error_without_direct_ppd_fallback(self, backend_type):
        backend = backend_type.return_value
        backend.select_profile.side_effect = RuntimeError("not authorized")

        with self.assertRaises(RuntimeError):
            main(["set", "balanced"])

        backend.set_gnome_profile.assert_not_called()


class SystemBackendSelectTests(unittest.TestCase):
    def setUp(self):
        self.backend = SystemBackend()
        self.backend.set_gnome_profile = MagicMock()

    def test_missing_daemon_falls_back_to_ppd(self):
        bus = MagicMock()
        bus.name_has_owner.return_value = False
        with patch("dbus.SystemBus", return_value=bus):
            result = self.backend.select_profile("balanced")
        self.assertEqual(result, "ppd")
        bus.get_object.assert_not_called()
        self.backend.set_gnome_profile.assert_called_once_with("balanced")

    def test_running_daemon_selection_does_not_touch_ppd(self):
        bus = MagicMock()
        bus.name_has_owner.return_value = True
        interface = MagicMock()
        with patch("dbus.SystemBus", return_value=bus), patch(
            "dbus.Interface", return_value=interface
        ):
            result = self.backend.select_profile("balanced")
        self.assertEqual(result, "daemon")
        interface.SelectProfile.assert_called_once_with("balanced")
        self.backend.set_gnome_profile.assert_not_called()

    def test_daemon_authorization_error_propagates_without_fallback(self):
        import dbus

        bus = MagicMock()
        bus.name_has_owner.return_value = True
        interface = MagicMock()
        interface.SelectProfile.side_effect = dbus.exceptions.DBusException(
            "not authorized",
            name="org.freedesktop.DBus.Error.AccessDenied",
        )
        with patch("dbus.SystemBus", return_value=bus), patch(
            "dbus.Interface", return_value=interface
        ):
            with self.assertRaises(dbus.exceptions.DBusException):
                self.backend.select_profile("balanced")
        self.backend.set_gnome_profile.assert_not_called()

    def test_daemon_validation_error_propagates_without_fallback(self):
        bus = MagicMock()
        bus.name_has_owner.return_value = True
        interface = MagicMock()
        interface.SelectProfile.side_effect = ValueError("unsupported profile")
        with patch("dbus.SystemBus", return_value=bus), patch(
            "dbus.Interface", return_value=interface
        ):
            with self.assertRaises(ValueError):
                self.backend.select_profile("balanced")
        self.backend.set_gnome_profile.assert_not_called()

    def test_daemon_disappearing_during_call_falls_back_to_ppd(self):
        import dbus

        bus = MagicMock()
        bus.name_has_owner.return_value = True
        interface = MagicMock()
        interface.SelectProfile.side_effect = dbus.exceptions.DBusException(
            "gone",
            name="org.freedesktop.DBus.Error.ServiceUnknown",
        )
        with patch("dbus.SystemBus", return_value=bus), patch(
            "dbus.Interface", return_value=interface
        ):
            result = self.backend.select_profile("balanced")
        self.assertEqual(result, "ppd")
        self.backend.set_gnome_profile.assert_called_once_with("balanced")


if __name__ == "__main__":
    unittest.main()
