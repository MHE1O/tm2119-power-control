import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "power"))

from tm2119_power import ProfileController, next_stnm
from tm2119_power.system import SystemBackend


class FakeBackend:
    def __init__(self):
        self.applied = []
        self.osd_events = []
        self.gnome_sets = []
        self.stnm = 0x01

    def apply_profile(self, profile):
        self.applied.append(profile)
        self.stnm = {"power-saver": 0x02, "balanced": 0x01, "performance": 0x03}[profile]

    def set_gnome_profile(self, profile):
        self.gnome_sets.append(profile)

    def show_osd(self, profile, source):
        self.osd_events.append((profile, source))


class ProfileControllerTests(unittest.TestCase):
    def test_gnome_selection_applies_matching_hardware_profile_and_osd(self):
        backend = FakeBackend()
        controller = ProfileController(backend)

        controller.handle_gnome_profile("power-saver")

        self.assertEqual(backend.applied, ["power-saver"])
        self.assertEqual(backend.gnome_sets, [])
        self.assertEqual(backend.osd_events, [("power-saver", "GNOME")])

    def test_fn_k_ec_change_updates_gnome_reapplies_hac1_and_shows_osd(self):
        backend = FakeBackend()
        backend.stnm = 0x03
        controller = ProfileController(backend)

        controller.handle_hotkey(0x03)

        self.assertEqual(backend.gnome_sets, ["performance"])
        self.assertEqual(backend.applied, ["performance"])
        self.assertEqual(backend.osd_events, [("performance", "Fn+K")])

    def test_profile_cycle_follows_eco_balanced_turbo_order(self):
        self.assertEqual(next_stnm(0x02), 0x01)
        self.assertEqual(next_stnm(0x01), 0x03)
        self.assertEqual(next_stnm(0x03), 0x02)


class DelayedStnmBackend(SystemBackend):
    """Simulated EC: STNM flips from old to new after ``settle`` seconds."""

    def __init__(self, old=0x02, new=0x01, settle=0.0):
        self.old = old
        self.new = new
        self.settle = settle
        self.start = time.monotonic()
        self.calls = 0

    def ensure_acpi(self):
        pass

    def get_stnm(self):
        self.calls += 1
        return self.new if time.monotonic() - self.start >= self.settle else self.old


class WaitForStnmChangeTests(unittest.TestCase):
    def test_returns_new_value_after_delayed_settle(self):
        backend = DelayedStnmBackend(old=0x02, new=0x01, settle=0.8)
        started = time.monotonic()
        result = backend.wait_for_stnm_change(0x02, timeout=2.0, interval=0.05)
        elapsed = time.monotonic() - started
        self.assertEqual(result, 0x01)
        self.assertGreaterEqual(elapsed, 0.75)
        self.assertLess(elapsed, 2.0)
        self.assertGreater(backend.calls, 1)

    def test_returns_promptly_when_stnm_already_changed(self):
        backend = DelayedStnmBackend(old=0x02, new=0x01, settle=0.0)
        started = time.monotonic()
        self.assertEqual(backend.wait_for_stnm_change(0x02), 0x01)
        self.assertLess(time.monotonic() - started, 0.3)

    def test_returns_none_when_stnm_never_changes(self):
        backend = DelayedStnmBackend(old=0x02, new=0x01, settle=999.0)
        started = time.monotonic()
        result = backend.wait_for_stnm_change(0x02, timeout=0.3, interval=0.05)
        self.assertIsNone(result)
        self.assertGreaterEqual(time.monotonic() - started, 0.3)


class FakeListener:
    def __init__(self):
        self.calls = 0

    def next_events(self):
        self.calls += 1
        return [("wmi", 0, 0x20)] if self.calls == 1 else []


class DaemonHotkeyTests(unittest.TestCase):
    def run_daemon_until_second_select(self, get_stnm):
        backend = SystemBackend()
        applied, gnome_sets, osd_events = [], [], []
        backend.ensure_acpi = lambda: None
        backend.acpi = lambda _expression: "0x16"
        backend.get_gnome_profile = lambda: "power-saver"
        backend.get_stnm = get_stnm
        backend.apply_profile = lambda profile: applied.append(profile)
        backend.set_gnome_profile = lambda profile: gnome_sets.append(profile)
        backend.show_osd = lambda profile, source: osd_events.append((profile, source))
        listener = FakeListener()
        select_calls = {"count": 0}

        def fake_select(_readers, _writers, _excepters, _timeout=None):
            select_calls["count"] += 1
            if select_calls["count"] == 1:
                return ([listener], [], [])
            raise KeyboardInterrupt

        with patch(
            "tm2119_power.acpi_events.AcpiEventListener", return_value=listener
        ), patch("select.select", fake_select):
            with self.assertRaises(KeyboardInterrupt):
                backend.daemon()
        return applied, gnome_sets, osd_events

    def test_delayed_stnm_new_profile_applied_and_announced_once(self):
        started = time.monotonic()

        def get_stnm():
            return 0x01 if time.monotonic() - started >= 0.8 else 0x02

        applied, gnome_sets, osd_events = self.run_daemon_until_second_select(get_stnm)
        # Startup applies power-saver once; the Fn+K press must then apply
        # only the *new* balanced profile, announced exactly once.
        self.assertEqual(applied, ["power-saver", "balanced"])
        self.assertEqual(gnome_sets, ["balanced"])
        self.assertEqual(osd_events, [("balanced", "Fn+K")])

    def test_unchanged_stnm_produces_no_reapply_and_no_osd(self):
        applied, gnome_sets, osd_events = self.run_daemon_until_second_select(lambda: 0x02)
        # Only the daemon-startup apply; the spurious Fn+K event is ignored.
        self.assertEqual(applied, ["power-saver"])
        self.assertEqual(gnome_sets, [])
        self.assertEqual(osd_events, [])

    def test_polling_detects_ec_change_without_wmi_event(self):
        # No WMI event fires (select always times out); the polling branch
        # must notice the STNM change on its own and sync GNOME + OSD.
        backend = SystemBackend()
        applied, gnome_sets, osd_events = [], [], []
        backend.ensure_acpi = lambda: None
        backend.acpi = lambda _expression: "0x16"
        backend.get_gnome_profile = lambda: "power-saver"
        backend.get_stnm = lambda: 0x01
        backend.apply_profile = lambda profile: applied.append(profile)
        backend.set_gnome_profile = lambda profile: gnome_sets.append(profile)
        backend.show_osd = lambda profile, source: osd_events.append((profile, source))
        listener = FakeListener()
        select_calls = {"count": 0}

        def fake_select(_readers, _writers, _excepters, _timeout=None):
            select_calls["count"] += 1
            if select_calls["count"] == 1:
                return ([], [], [])
            raise KeyboardInterrupt

        with patch(
            "tm2119_power.acpi_events.AcpiEventListener", return_value=listener
        ), patch("select.select", fake_select):
            with self.assertRaises(KeyboardInterrupt):
                backend.daemon()

        # Startup applies power-saver; polling then applies balanced once.
        self.assertEqual(applied, ["power-saver", "balanced"])
        self.assertEqual(gnome_sets, ["balanced"])
        self.assertEqual(osd_events, [("balanced", "Fn+K")])


if __name__ == "__main__":
    unittest.main()
