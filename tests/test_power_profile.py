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


if __name__ == "__main__":
    unittest.main()
