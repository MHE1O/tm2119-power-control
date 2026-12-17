import copy
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power import PROFILE_TO_STNM
from tm2119_power.activity import PerfActivity, SteamActivity, SteamActivityTracker
from tm2119_power.adapters import (
    APPLICATION_ID,
    DISPLAY_DEVICE_PATH,
    PPDClient,
    PowerState,
    UPowerClient,
)
from tm2119_power.config import PolicyConfig, load_policy_config, save_policy_config
from tm2119_power.daemon import PowerDaemonCore, ReconcileCoalescer
from tm2119_power.inhibit import InhibitionManager
from tm2119_power.state import JsonStateStore, read_status_snapshot


class FakePPDRaw:
    def __init__(self, selected_base="balanced", actions_enabled=False):
        self.selected_base = selected_base
        self.holds = []
        self._cookies = {}
        self._next_cookie = 1
        self.actions_info = [
            {"Name": "amdgpu_dpm", "Description": "DPM", "Enabled": actions_enabled},
            {"Name": "trickle_charge", "Description": "Charge", "Enabled": True},
        ]
        self.set_calls = []
        self.method_calls = []
        self.get_all_error = None

    def _effective(self):
        profiles = {hold["Profile"] for hold in self.holds}
        if "power-saver" in profiles:
            return "power-saver"
        if "performance" in profiles:
            return "performance"
        return self.selected_base

    def _props(self):
        return {
            "ActiveProfile": self._effective(),
            "ActiveProfileHolds": [
                {
                    "ApplicationId": hold["ApplicationId"],
                    "Profile": hold["Profile"],
                    "Reason": hold["Reason"],
                }
                for hold in self.holds
            ],
            "Actions": [],
            "ActionsInfo": copy.deepcopy(self.actions_info),
        }

    def get_all(self, interface):
        if self.get_all_error is not None:
            raise self.get_all_error
        return copy.deepcopy(self._props())

    def set_property(self, interface, name, value):
        self.set_calls.append((interface, name, value))
        if name == "ActiveProfile":
            if value == self._effective():
                return
            self.selected_base = value
            self.holds = []
            self._cookies.clear()

    def call_method(self, interface, method, *args):
        self.method_calls.append((interface, method, args))
        if method == "HoldProfile":
            profile, reason, application_id = args
            cookie = self._next_cookie
            self._next_cookie += 1
            hold = {
                "ApplicationId": application_id,
                "Profile": profile,
                "Reason": reason,
            }
            self.holds.append(hold)
            self._cookies[cookie] = hold
            return cookie
        if method == "ReleaseProfile":
            cookie = int(args[0])
            hold = self._cookies.pop(cookie, None)
            if hold is not None:
                self.holds.remove(hold)
            return None
        if method == "SetActionEnabled":
            action, enabled = args
            for entry in self.actions_info:
                if entry["Name"] == action:
                    entry["Enabled"] = bool(enabled)
            return None
        raise RuntimeError(f"unknown method {method}")

    # Test helpers that simulate PPD / GNOME / external changes.
    def add_external_hold(self, profile="power-saver", application_id="other-app"):
        self.holds.append({
            "ApplicationId": application_id,
            "Profile": profile,
            "Reason": "external hold",
        })

    def remove_external_holds(self):
        self.holds = [
            hold for hold in self.holds
            if hold["ApplicationId"] == APPLICATION_ID
        ]

    def force_gnome_profile(self, profile):
        self.selected_base = profile
        self.holds = []
        self._cookies.clear()


class FakeUPower:
    def __init__(self, on_ac=True, percentage=80.0, battery_state="discharging"):
        self.line_power_paths = ["/org/freedesktop/UPower/devices/line_power_ACAD"]
        self.line_online = {self.line_power_paths[0]: bool(on_ac)}
        self.state = PowerState(
            on_ac=on_ac,
            percentage=percentage,
            battery_state=battery_state,
            line_power_paths=tuple(self.line_power_paths),
            line_power_online=(bool(on_ac),),
        )

    def refresh(self):
        return self.state

    def set_state(self, on_ac=None, percentage=None, battery_state=None):
        if on_ac is not None:
            self.line_online[self.line_power_paths[0]] = bool(on_ac)
        if percentage is not None:
            self.state.percentage = float(percentage)
        if battery_state is not None:
            self.state.battery_state = battery_state
        self.state.on_ac = any(self.line_online.values()) if self.line_power_paths else False
        return self.state

    def on_properties_changed(self, path, interface, changed, invalidated=()):
        if path in self.line_power_paths and "Online" in changed:
            self.line_online[path] = bool(changed["Online"])
        elif path == DISPLAY_DEVICE_PATH:
            if "Percentage" in changed:
                self.state.percentage = float(changed["Percentage"])
            if "State" in changed:
                mapping = {1: "charging", 2: "discharging"}
                self.state.battery_state = mapping.get(int(changed["State"]), "unknown")
            if "Online" in changed and not self.line_power_paths:
                self.line_online[""] = bool(changed["Online"])
        if self.line_power_paths:
            self.state.on_ac = any(self.line_online.values())
        self.state.line_power_online = tuple(
            bool(self.line_online.get(p, False)) for p in self.line_power_paths
        )
        return self.state


class FakeBackend:
    def __init__(self, initial="balanced"):
        self.applied = []
        self.osds = []
        self.warnings = []
        self.acpi_calls = 0
        self.acpi_event = 0x16
        self.stnm = PROFILE_TO_STNM[initial]
        self.stnm_error = None
        self.apply_error = None

    def apply_profile(self, profile):
        if self.apply_error is not None:
            raise self.apply_error
        self.applied.append(profile)
        self.stnm = PROFILE_TO_STNM[profile]

    def get_stnm(self):
        if self.stnm_error is not None:
            raise self.stnm_error
        return self.stnm

    def acpi(self, expression):
        self.acpi_calls += 1
        return hex(self.acpi_event)

    def show_osd(self, profile, source):
        self.osds.append((profile, source))

    def show_warning(self, title, body):
        self.warnings.append((title, body))


class FakeSteamScanner:
    def __init__(self):
        self.result = SteamActivity(False)
        self.scan_calls = 0

    def scan(self):
        self.scan_calls += 1
        return self.result


class FakePerfDetector:
    def __init__(self):
        self.result = PerfActivity(False)
        self.app_ids = ()
        self.scan_calls = 0

    def set_app_ids(self, ids):
        self.app_ids = tuple(ids)

    def scan(self):
        self.scan_calls += 1
        return self.result


class FakeInhibitionClient:
    def __init__(self):
        self.acquired = []
        self.released = []

    def acquire(self, uid=None):
        self.acquired.append(uid)
        return {"uid": uid}

    def release(self, handles):
        self.released.append(handles)


class FakeSideEffects:
    def __init__(self):
        self.reconcile_calls = []
        self.restore_calls = 0
        self.status_value = {
            "refresh": {"enabled": True, "active": False, "pending": False},
            "brightness": {"enabled": False, "active": False, "pending": False, "percent": 80},
            "usb": {"enabled": True, "active_devices": {}, "pending": False},
            "xray": {"enabled": True, "active": False, "pending": False, "interval_seconds": 30},
            "amdgpu_dpm": {
                "supported": True,
                "toggle_enabled": True,
                "automatic_policy": True,
                "desired": True,
                "current_enabled": True,
                "prior_enabled": False,
                "changed": False,
            },
        }

    def reconcile(self, on_battery, config):
        self.reconcile_calls.append((on_battery, config))
        self.status_value["amdgpu_dpm"]["automatic_policy"] = config.automatic_policy
        return self.status_value

    def restore_all(self):
        self.restore_calls += 1
        return self.status_value

    def status(self):
        return self.status_value


class DaemonHarness:
    def __init__(self, testcase, *, config=None, selected_base="balanced",
                 on_ac=True, percentage=80.0, initial_hardware=None,
                 actions_enabled=False, schedule_reconcile=None):
        self.test = testcase
        self.tmp = testcase.temporary
        root = Path(self.tmp.name)
        self.config_path = root / "policy.conf"
        self.state_path = root / "state.json"
        self.runtime_store = JsonStateStore(root / "runtime.json")
        self.conflict_store = JsonStateStore(root / "conflict.json")
        if config is not None:
            save_policy_config(config, self.config_path)
        self.ppd_raw = FakePPDRaw(selected_base=selected_base, actions_enabled=actions_enabled)
        self.ppd = PPDClient(self.ppd_raw)
        self.upower = FakeUPower(on_ac, percentage)
        self.backend = FakeBackend(initial_hardware or selected_base)
        self.clock = {"now": 0.0}
        self.scanner = FakeSteamScanner()
        self.tracker = SteamActivityTracker(self.scanner, grace_seconds=3.0, clock=lambda: self.clock["now"])
        self.perf = FakePerfDetector()
        self.inhibition_client = FakeInhibitionClient()
        self.inhibition = InhibitionManager(self.inhibition_client, enabled=True)
        self.side_effects = FakeSideEffects()
        self.schedule = schedule_reconcile
        self.core = PowerDaemonCore(
            ppd=self.ppd,
            upower=self.upower,
            backend=self.backend,
            config_path=self.config_path,
            state_path=self.state_path,
            runtime_store=self.runtime_store,
            conflict_store=self.conflict_store,
            steam_tracker=self.tracker,
            perf_detector=self.perf,
            inhibition=self.inhibition,
            side_effects=self.side_effects,
            clock=lambda: self.clock["now"],
            schedule_reconcile=self.schedule,
        )

    def initialize(self):
        return self.core.initialize()

    def set_game(self, active, app_ids=("123",), uids=(1000,), pids=(1,)):
        self.scanner.result = SteamActivity(
            active=active,
            app_ids=tuple(app_ids) if active else (),
            pids=tuple(pids) if active else (),
            uids=tuple(uids) if active else (),
        )

    def set_battery(self, on_ac):
        self.upower.set_state(on_ac=on_ac)
        return self.core.reconcile(reason="test-power-change")

    def hold_calls(self):
        return [call for call in self.ppd_raw.method_calls if call[1] == "HoldProfile"]

    def release_calls(self):
        return [call for call in self.ppd_raw.method_calls if call[1] == "ReleaseProfile"]


class DaemonStartupAndHotkeyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temporary.cleanup()

    def test_unchanged_state_is_noop_at_startup(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        snapshot = harness.initialize()
        self.assertEqual(harness.backend.applied, [])
        self.assertEqual(harness.backend.osds, [])
        self.assertEqual(harness.ppd_raw.set_calls, [])
        self.assertEqual(snapshot["base_profile"], "balanced")
        self.assertEqual(snapshot["effective_profile"], "balanced")
        self.assertEqual(snapshot["power_source"], "ac")
        saved = read_status_snapshot(harness.state_path)
        self.assertEqual(saved["service_running"], True)
        self.assertEqual(saved["policy_state"]["power_source"], "ac")
        self.assertEqual(len(harness.side_effects.reconcile_calls), 1)
        # No WMI/EVFN ACPI call happens during idle reconciliation.
        self.assertEqual(harness.backend.acpi_calls, 0)

    def test_battery_default_applies_power_saver_and_osd_once(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=False)
        snapshot = harness.initialize()
        self.assertEqual(harness.backend.applied, ["power-saver"])
        self.assertEqual(harness.backend.osds, [("power-saver", "Policy")])
        self.assertEqual(snapshot["active_policy_source"], "automatic-battery")
        self.assertEqual(snapshot["effective_profile"], "power-saver")

    def test_delayed_fn_k_stnm_applied_and_announced_once(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        self.assertTrue(harness.core.handle_wmi_notification())
        self.assertTrue(harness.core.hotkey_waiting)
        self.assertFalse(harness.core.check_hotkey_wait())
        harness.clock["now"] = 0.8
        harness.backend.stnm = PROFILE_TO_STNM["performance"]
        self.assertTrue(harness.core.check_hotkey_wait())
        self.assertEqual(harness.backend.applied, ["performance"])
        self.assertEqual(harness.backend.osds, [("performance", "Fn+K")])
        self.assertEqual(harness.ppd.active_profile, "performance")
        self.assertEqual(harness.core.engine.base_profile, "performance")
        # A second reconcile must not duplicate OSD/apply.
        harness.core.reconcile(reason="test")
        self.assertEqual(harness.backend.applied, ["performance"])
        self.assertEqual(harness.backend.osds, [("performance", "Fn+K")])

    def test_spurious_hotkey_without_stnm_change_is_ignored(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        self.assertTrue(harness.core.handle_wmi_notification())
        harness.clock["now"] = 2.1
        self.assertFalse(harness.core.check_hotkey_wait())
        self.assertFalse(harness.core.hotkey_waiting)
        self.assertEqual(harness.backend.applied, [])
        self.assertEqual(harness.backend.osds, [])
        self.assertEqual(harness.ppd_raw.set_calls, [])

    def test_wmi_non_hotkey_event_ignored(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        harness.backend.acpi_event = 0x17
        self.assertFalse(harness.core.handle_wmi_notification())
        self.assertFalse(harness.core.hotkey_waiting)

    def test_activity_poll_detects_game_start_and_exit_with_grace(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        self.assertEqual(harness.backend.applied, [])
        harness.set_game(True)
        self.assertTrue(harness.core.poll_activity())
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.applied, ["performance"])
        self.assertTrue(harness.inhibition.active)
        # No change on further polls.
        self.assertFalse(harness.core.poll_activity())

        harness.set_game(False)
        harness.clock["now"] = 1.0
        self.assertFalse(harness.core.poll_activity())
        self.assertTrue(harness.ppd.own_hold_present())
        harness.clock["now"] = 3.9
        self.assertFalse(harness.core.poll_activity())
        self.assertTrue(harness.ppd.own_hold_present())
        harness.clock["now"] = 4.1
        self.assertTrue(harness.core.poll_activity())
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.applied[-1], "balanced")
        self.assertFalse(harness.inhibition.active)

    def test_fallback_scope_flag_reported_in_status(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.scanner.result = SteamActivity(
            True, ("123",), (1,), (1000,), used_fallback=True
        )
        harness.initialize()
        self.assertTrue(harness.core.last_status["activity"]["steam_scope_fallback"])
        self.assertEqual(harness.core.last_status["activity"]["game_app_ids"], ["123"])

    def test_ec_only_polling_treated_as_manual_selection(self):
        harness = DaemonHarness(self, selected_base="power-saver", on_ac=False)
        harness.initialize()
        self.assertEqual(harness.backend.applied, [])
        harness.backend.stnm = PROFILE_TO_STNM["balanced"]
        self.assertTrue(harness.core.poll_ec())
        self.assertEqual(harness.ppd.active_profile, "balanced")
        self.assertEqual(harness.backend.applied, ["balanced"])
        self.assertEqual(harness.backend.osds, [("balanced", "Fn+K")])
        self.assertEqual(harness.core.engine.base_profile, "balanced")
        # Unchanged EC state produces no action.
        self.assertFalse(harness.core.poll_ec())
        self.assertEqual(len(harness.backend.applied), 1)

    def test_manual_base_survives_service_restart_same_source(self):
        harness = DaemonHarness(self, selected_base="power-saver", on_ac=False)
        harness.initialize()
        harness.core.select_profile("balanced", "cli")
        self.assertEqual(harness.core.engine.base_profile, "balanced")
        self.assertEqual(harness.ppd.active_profile, "balanced")
        snapshot = read_status_snapshot(harness.state_path)
        self.assertEqual(snapshot["policy_state"]["manual_base"]["battery"], "balanced")

        # New daemon instance, same config/state/power source.
        harness2 = DaemonHarness(self, selected_base="balanced", on_ac=False)
        snapshot2 = harness2.initialize()
        self.assertEqual(snapshot2["base_profile"], "balanced")
        self.assertEqual(snapshot2["effective_profile"], "balanced")
        self.assertEqual(harness2.backend.applied, [])
        self.assertEqual(harness2.backend.osds, [])

        # A power-source transition clears the unremembered selection.
        harness2.set_battery(on_ac=True)
        harness2.set_battery(on_ac=False)
        self.assertEqual(harness2.core.engine.base_profile, "power-saver")

    def test_coalesced_ppd_events_trigger_one_reconcile(self):
        scheduled = []
        harness = DaemonHarness(
            self,
            selected_base="balanced",
            on_ac=True,
            schedule_reconcile=lambda reason: scheduled.append(reason),
        )
        harness.initialize()
        scheduled.clear()
        coalescer = ReconcileCoalescer(
            reconcile=lambda reason=None: harness.core.reconcile(reason=reason),
            idle_add=lambda callback: scheduled.append(callback),
        )
        harness.core.schedule_reconcile = coalescer.request
        for index in range(3):
            harness.core.notify_ppd_changed(
                "org.freedesktop.UPower.PowerProfiles",
                {"ActiveProfile": "balanced"},
                [],
            )
        self.assertEqual(len(scheduled), 1)
        scheduled[0]()
        self.assertEqual(coalescer.flush_count, 1)
        self.assertEqual(len([c for c in scheduled if callable(c)]), 1)

    def test_stop_cleanup_releases_hold_inhibition_and_restores_side_effects(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertTrue(harness.core.engine.own_hold_active)
        self.assertTrue(harness.inhibition.active)
        harness.core.stop()
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertFalse(harness.inhibition.active)
        self.assertGreaterEqual(len(harness.inhibition_client.released), 1)
        self.assertEqual(harness.side_effects.restore_calls, 1)
        snapshot = read_status_snapshot(harness.state_path)
        self.assertFalse(snapshot["service_running"])


class DaemonGameAndHoldTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temporary.cleanup()

    def test_ac_game_holds_performance_and_battery_unplug_releases(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        harness.set_game(True)
        snapshot = harness.core.reconcile(reason="game-start")
        self.assertTrue(snapshot["activity"]["game_active"])
        self.assertEqual(snapshot["activity"]["game_app_ids"], ["123"])
        self.assertTrue(snapshot["holds"]["own"])
        self.assertEqual(harness.ppd.active_profile, "performance")
        self.assertEqual(harness.backend.applied, ["performance"])
        self.assertEqual(harness.backend.osds, [("performance", "Steam")])
        self.assertTrue(harness.inhibition.active)
        self.assertEqual(harness.inhibition_client.acquired, [1000])
        self.assertEqual(harness.hold_calls()[0][2], (
            "performance", "Steam game active", APPLICATION_ID
        ))

        snapshot = harness.set_battery(False)
        self.assertFalse(snapshot["holds"]["own"])
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd.active_profile, "power-saver")
        self.assertEqual(harness.backend.applied, ["performance", "power-saver"])
        self.assertEqual(harness.backend.osds[-1], ("power-saver", "Policy"))
        self.assertTrue(harness.side_effects.reconcile_calls[-1][0])
        # Game active on battery still inhibits idle/screensaver.
        self.assertTrue(harness.inhibition.active)

        snapshot = harness.set_battery(True)
        self.assertTrue(snapshot["holds"]["own"])
        self.assertEqual(harness.ppd.active_profile, "performance")
        self.assertEqual(harness.backend.applied[-1], "performance")

        # Game exit is held through grace, then restores AC base balanced.
        harness.set_game(False)
        harness.clock["now"] = 1.0
        harness.core.reconcile(reason="still-grace")
        self.assertTrue(harness.core.engine.game_active)
        self.assertTrue(harness.ppd.own_hold_present())
        harness.clock["now"] = 4.1
        snapshot = harness.core.reconcile(reason="exit-grace")
        self.assertFalse(harness.core.engine.game_active)
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd.active_profile, "balanced")
        self.assertEqual(harness.backend.applied[-1], "balanced")
        self.assertEqual(len(harness.backend.osds), 4)
        self.assertFalse(harness.inhibition.active)

    def test_battery_game_leaves_manual_profile_unchanged(self):
        harness = DaemonHarness(self, selected_base="power-saver", on_ac=False)
        harness.initialize()
        harness.core.select_profile("balanced", "cli")
        self.assertEqual(harness.backend.applied, ["balanced"])
        harness.set_game(True)
        snapshot = harness.core.reconcile(reason="game-start")
        self.assertEqual(snapshot["effective_profile"], "balanced")
        self.assertEqual(harness.ppd.active_profile, "balanced")
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.applied, ["balanced"])
        self.assertEqual(len(harness.backend.osds), 1)
        self.assertTrue(harness.inhibition.active)

    def test_manual_selection_during_game_releases_hold_and_does_not_rehold(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertTrue(harness.ppd.own_hold_present())
        harness.core.select_profile("balanced", "cli")
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd.active_profile, "balanced")
        self.assertEqual(harness.core.engine.base_profile, "balanced")
        self.assertTrue(harness.core.engine.suppress_activity)
        harness.core.reconcile(reason="still-game")
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd.active_profile, "balanced")
        # Next activation can re-trigger.
        harness.set_game(False)
        harness.tracker.set_grace(0.0)
        harness.core.reconcile(reason="game-end")
        harness.set_game(True, app_ids=("456",))
        harness.core.reconcile(reason="new-game")
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd.active_profile, "performance")

    def test_quick_settings_change_releases_hold_and_updates_base(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertTrue(harness.ppd.own_hold_present())
        # Simulate GNOME Quick Settings writing a different ActiveProfile,
        # which PPD accepts and releases all holds.
        harness.ppd_raw.force_gnome_profile("balanced")
        snapshot = harness.core.reconcile(reason="gnome-signal")
        self.assertEqual(snapshot["base_profile"], "balanced")
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.osds[-1], ("balanced", "GNOME"))
        self.assertTrue(harness.core.engine.suppress_activity)

    def test_manual_matching_held_profile_is_recorded_without_write_or_rehold(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        applied_before = list(harness.backend.applied)
        osd_before = list(harness.backend.osds)
        sets_before = len(harness.ppd_raw.set_calls)
        harness.core.select_profile("performance", "cli")
        self.assertEqual(harness.core.engine.base_profile, "performance")
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(len(harness.ppd_raw.set_calls), sets_before)
        self.assertEqual(harness.backend.applied, applied_before)
        self.assertEqual(harness.backend.osds, osd_before)

    def test_external_power_saver_hold_precedence_and_release(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertEqual(harness.ppd.active_profile, "performance")
        # External program holds power-saver: effective profile overrides game.
        harness.ppd_raw.add_external_hold("power-saver")
        snapshot = harness.core.reconcile(reason="external-hold")
        self.assertEqual(snapshot["effective_profile"], "power-saver")
        self.assertEqual(harness.backend.osds[-1], ("power-saver", "PPD hold"))
        self.assertEqual(snapshot["holds"]["external"][0]["application_id"], "other-app")
        self.assertTrue(harness.ppd.own_hold_present())
        # External hold release resumes our performance hold.
        harness.ppd_raw.remove_external_holds()
        snapshot = harness.core.reconcile(reason="external-release")
        self.assertEqual(snapshot["effective_profile"], "performance")
        self.assertEqual(harness.backend.osds[-1], ("performance", "Steam"))
        self.assertEqual(harness.core.engine.base_profile, "balanced")

    def test_external_hold_release_reconciles_pending_base_without_transient_osd(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        harness.ppd_raw.add_external_hold("power-saver")
        harness.core.reconcile(reason="external-hold")
        self.assertEqual(harness.backend.osds[-1], ("power-saver", "PPD hold"))
        # Change AC base while external hold is active: base write must defer.
        harness.core.update_policy({"ac_profile": "performance"})
        self.assertEqual(harness.ppd_raw.selected_base, "balanced")
        self.assertEqual(harness.ppd.active_profile, "power-saver")
        # Release external hold: PPD briefly returns its stale selected base
        # balanced, but daemon must reconcile directly to pending performance.
        osds_before = list(harness.backend.osds)
        harness.ppd_raw.remove_external_holds()
        snapshot = harness.core.reconcile(reason="external-release")
        self.assertEqual(snapshot["base_profile"], "performance")
        self.assertEqual(snapshot["effective_profile"], "performance")
        self.assertEqual(harness.ppd.active_profile, "performance")
        self.assertEqual(harness.backend.applied[-1], "performance")
        self.assertEqual(harness.backend.osds, [*osds_before, ("performance", "Policy")])
        self.assertEqual(harness.core.engine.base_profile, "performance")
        self.assertNotIn("balanced", harness.backend.applied)

    def test_performance_apps_override_and_skipped_scans(self):
        harness = DaemonHarness(
            self,
            config=PolicyConfig(performance_apps=("com.example.App",)),
            selected_base="balanced",
            on_ac=True,
        )
        harness.perf.result = PerfActivity(True, ("com.example.App",), ("scope",))
        harness.initialize()
        snapshot = harness.core.reconcile(reason="perf-app")
        self.assertEqual(snapshot["active_policy_source"], "performance-app-ac")
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.osds[-1], ("performance", "Performance app"))

        # Battery leaves base unchanged and releases hold.
        harness.upower.set_state(on_ac=False)
        snapshot = harness.core.reconcile(reason="unplug")
        self.assertEqual(snapshot["effective_profile"], "power-saver")
        self.assertFalse(harness.ppd.own_hold_present())

        # Empty list skips performance-app scanning.
        calls_before = harness.perf.scan_calls
        harness.core.update_policy({"performance_apps": []})
        self.assertEqual(harness.perf.scan_calls, calls_before)

        # Automatic policy disabled skips both activity scans.
        steam_calls = harness.scanner.scan_calls
        perf_calls = harness.perf.scan_calls
        harness.core.update_policy({"performance_apps": ["com.example.App"], "automatic_policy": False})
        self.assertEqual(harness.scanner.scan_calls, steam_calls)
        self.assertEqual(harness.perf.scan_calls, perf_calls)
        self.assertFalse(harness.inhibition.active)

    def test_master_toggle_preserves_profile_releases_hold_and_restores_side_effects(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertEqual(harness.ppd.active_profile, "performance")
        applied_before = list(harness.backend.applied)
        osds_before = list(harness.backend.osds)
        harness.core.update_policy({"automatic_policy": False})
        self.assertEqual(harness.ppd.active_profile, "performance")
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.applied, applied_before)
        self.assertEqual(harness.backend.osds, osds_before)
        self.assertFalse(harness.inhibition.active)
        self.assertFalse(harness.side_effects.reconcile_calls[-1][1].automatic_policy)
        self.assertFalse(harness.core.last_status["automatic_policy"])
        # Re-enable reacquires the AC game hold and applies side effects.
        harness.core.update_policy({"automatic_policy": True})
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd.active_profile, "performance")
        self.assertTrue(harness.side_effects.reconcile_calls[-1][1].automatic_policy)

    def test_low_battery_warning_then_apply_after_game_exit(self):
        harness = DaemonHarness(
            self,
            config=PolicyConfig(battery_profile="balanced"),
            selected_base="balanced",
            on_ac=False,
            percentage=21.0,
        )
        harness.set_game(True)
        harness.initialize()
        self.assertEqual(harness.backend.osds, [])
        harness.upower.set_state(percentage=20.0)
        snapshot = harness.core.reconcile(reason="low-battery")
        self.assertEqual(snapshot["low_battery"]["active"], False)
        self.assertTrue(snapshot["low_battery"]["pending_after_game"])
        self.assertEqual(len(harness.backend.warnings), 1)
        self.assertEqual(harness.backend.warnings[0][0], "Low battery")
        # Warning repeated reconcile does not duplicate OSD.
        harness.core.reconcile(reason="low-battery-again")
        self.assertEqual(len(harness.backend.warnings), 1)
        self.assertEqual(harness.backend.osds, [])
        # Game exit applies power-saver after grace.
        harness.set_game(False)
        harness.clock["now"] = 1.0
        harness.core.reconcile(reason="grace")
        harness.clock["now"] = 4.1
        snapshot = harness.core.reconcile(reason="game-exit")
        self.assertEqual(snapshot["effective_profile"], "power-saver")
        self.assertTrue(snapshot["low_battery"]["active"])
        self.assertEqual(harness.backend.applied, ["power-saver"])
        self.assertEqual(harness.backend.osds, [("power-saver", "Low battery")])

    def test_low_battery_disabled_rule_and_live_threshold_change(self):
        harness = DaemonHarness(
            self,
            config=PolicyConfig(battery_profile="balanced", low_battery_enabled=False),
            selected_base="balanced",
            on_ac=False,
            percentage=10.0,
        )
        harness.initialize()
        self.assertEqual(harness.ppd.active_profile, "balanced")
        self.assertFalse(harness.core.last_status["low_battery"]["active"])
        harness.core.update_policy({"low_battery_enabled": True, "low_battery_threshold": 15})
        self.assertEqual(harness.ppd.active_profile, "power-saver")
        self.assertTrue(harness.core.last_status["low_battery"]["active"])
        # Persisted live update is reloadable from the config file.
        reloaded = load_policy_config(harness.config_path)
        self.assertTrue(reloaded.low_battery_enabled)
        self.assertEqual(reloaded.low_battery_threshold, 15)

    def test_low_battery_manual_choice_wins_until_ac_and_rearms(self):
        harness = DaemonHarness(
            self,
            config=PolicyConfig(battery_profile="balanced"),
            selected_base="balanced",
            on_ac=False,
            percentage=15.0,
        )
        harness.initialize()
        self.assertEqual(harness.core.last_status["low_battery"]["active"], True)
        self.assertEqual(harness.backend.applied, ["power-saver"])
        harness.core.select_profile("balanced", "cli")
        self.assertEqual(harness.core.last_status["low_battery"]["active"], False)
        self.assertTrue(harness.core.last_status["low_battery"]["manual_during_low_battery"])
        self.assertEqual(harness.ppd.active_profile, "balanced")
        harness.core.reconcile(reason="still-low")
        self.assertEqual(harness.ppd.active_profile, "balanced")
        harness.set_battery(True)
        harness.set_battery(False)
        self.assertEqual(harness.ppd.active_profile, "power-saver")
        self.assertEqual(harness.core.last_status["low_battery"]["active"], True)


class StatusSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temporary.cleanup()

    def test_atomic_snapshot_write_read_and_malformed(self):
        from tm2119_power.state import write_status_snapshot, read_status_snapshot
        path = Path(self.temporary.name) / "state.json"
        write_status_snapshot({"a": 1, "nested": {"b": [1, 2]}}, path)
        self.assertEqual(read_status_snapshot(path), {"a": 1, "nested": {"b": [1, 2]}})
        self.assertIsNone(read_status_snapshot(Path(self.temporary.name) / "missing.json"))
        path.write_text("{not json")
        self.assertIsNone(read_status_snapshot(path))

    def test_status_format_preserves_existing_lines_with_and_without_snapshot(self):
        from tm2119_power.status import format_full_status
        system = [
            "GNOME ActiveProfile: balanced",
            "EC STNM: 0x1",
            "DPTC: 0x0",
            "CPU EPP: balance_performance",
        ]
        snapshot = {
            "service_running": True,
            "power_source": "battery",
            "battery_percentage": 19.0,
            "battery_state": "discharging",
            "automatic_policy": True,
            "base_profile": "balanced",
            "effective_profile": "power-saver",
            "active_policy_source": "low-battery",
            "low_battery": {
                "enabled": True,
                "threshold": 20,
                "active": True,
                "warning_shown": False,
                "manual_during_low_battery": False,
                "pending_after_game": False,
            },
            "activity": {
                "game_active": False,
                "game_app_ids": [],
                "performance_apps_active": False,
                "performance_app_ids": [],
                "inhibition_active": False,
                "inhibition_enabled": True,
            },
            "holds": {"own": False, "external": []},
            "side_effects": {
                "refresh": {
                    "enabled": True,
                    "active": True,
                    "target_mode": "2880x1800@60.001",
                    "prior_mode": "2880x1800@90.001",
                    "pending": False,
                },
                "brightness": {"enabled": False, "active": False, "percent": 80, "pending": False},
                "usb": {"enabled": True, "active_devices": {"8-1.1": {"id": "046d:c52f"}}, "pending": False},
                "xray": {"enabled": True, "active": True, "interval_seconds": 30, "pending": False},
                "amdgpu_dpm": {
                    "supported": True,
                    "toggle_enabled": True,
                    "automatic_policy": True,
                    "current_enabled": True,
                    "prior_enabled": False,
                },
            },
        }
        text = format_full_status(system, snapshot)
        lines = text.splitlines()
        self.assertEqual(lines[:4], system)
        self.assertIn("Power source: BATTERY", lines)
        self.assertIn("Base profile: balanced", lines)
        self.assertIn("Effective profile: power-saver", lines)
        self.assertIn("Active policy source: low-battery", lines)
        self.assertIn("Low-battery override: active (threshold 20%, rule enabled)", lines)
        self.assertIn("Refresh: active (2880x1800@60.001 from 2880x1800@90.001) (policy enabled)", lines)
        self.assertIn("USB autosuspend: active (8-1.1) (policy enabled)", lines)
        self.assertIn("Xray timer: active (30s) (policy enabled)", lines)
        self.assertIn("amdgpu_dpm: enabled (toggle enabled, prior disabled)", lines)

        unavailable = format_full_status(system, None)
        self.assertIn("Policy state: unavailable (service not running)", unavailable)

    def test_system_backend_status_reads_snapshot_env(self):
        from unittest.mock import patch
        from tm2119_power.state import write_status_snapshot
        from tm2119_power.system import SystemBackend
        state_path = Path(self.temporary.name) / "state.json"
        write_status_snapshot(
            {
                "service_running": True,
                "power_source": "ac",
                "battery_percentage": 80.0,
                "battery_state": "charging",
                "automatic_policy": True,
                "base_profile": "balanced",
                "effective_profile": "balanced",
                "active_policy_source": "automatic-ac",
                "low_battery": {"enabled": True, "threshold": 20, "active": False},
                "activity": {"game_active": False, "performance_apps_active": False},
                "holds": {"own": False, "external": []},
                "side_effects": {},
            },
            state_path,
        )
        backend = SystemBackend()
        backend.get_gnome_profile = lambda: "balanced"
        backend.get_stnm = lambda: 0x01
        backend.get_dptc = lambda: 0
        with patch.dict("os.environ", {"TM2119_STATE_FILE": str(state_path)}), \
             patch("tm2119_power.system.glob.glob", return_value=[]):
            output = backend.status()
        self.assertTrue(output.startswith(
            "GNOME ActiveProfile: balanced\nEC STNM: 0x01\nDPTC: 0x00\nCPU EPP: unavailable\n"
        ))
        self.assertIn("Power source: AC", output)
        self.assertIn("Base profile: balanced", output)


class StubSideEffect:
    def __init__(self):
        self.pending = False
        self.calls = []

    def reconcile(self, *args):
        self.calls.append(args)
        return {}

    def status(self):
        return {}


class DaemonSideEffectIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temporary.cleanup()

    def test_amdgpu_dpm_follows_master_toggle_and_ppd_restart(self):
        from tm2119_power.side_effects import PpdActionController, SideEffectCoordinator

        harness = DaemonHarness(
            self,
            selected_base="balanced",
            on_ac=True,
            actions_enabled=False,
            config=PolicyConfig(amdgpu_dpm_enabled=True),
        )
        controller = PpdActionController(harness.ppd, harness.conflict_store)
        harness.core.side_effects = SideEffectCoordinator(
            refresh=StubSideEffect(),
            brightness=StubSideEffect(),
            usb=StubSideEffect(),
            xray=StubSideEffect(),
            ppd_action=controller,
        )
        harness.initialize()
        self.assertTrue(harness.ppd.action_enabled("amdgpu_dpm"))
        self.assertEqual(
            harness.conflict_store.load()["amdgpu_dpm"]["enabled"], False
        )
        harness.core.update_policy({"automatic_policy": False})
        self.assertFalse(harness.ppd.action_enabled("amdgpu_dpm"))
        harness.core.update_policy({"automatic_policy": True})
        self.assertTrue(harness.ppd.action_enabled("amdgpu_dpm"))
        harness.core.update_policy({"amdgpu_dpm_enabled": False})
        self.assertFalse(harness.ppd.action_enabled("amdgpu_dpm"))
        harness.core.update_policy({"amdgpu_dpm_enabled": True})
        self.assertTrue(harness.ppd.action_enabled("amdgpu_dpm"))

        # Simulate a PPD/package restart resetting the action to its persisted
        # disabled state; the daemon must reassert it on restart detection.
        harness.ppd_raw.actions_info[0]["Enabled"] = False
        harness.core.handle_ppd_restart()
        self.assertTrue(harness.ppd.action_enabled("amdgpu_dpm"))

        # With the toggle off, a PPD restart must restore the recorded prior.
        harness.core.update_policy({"amdgpu_dpm_enabled": False})
        self.assertFalse(harness.ppd.action_enabled("amdgpu_dpm"))
        harness.ppd_raw.actions_info[0]["Enabled"] = True
        harness.core.handle_ppd_restart()
        self.assertFalse(harness.ppd.action_enabled("amdgpu_dpm"))

        harness.core.stop()
        self.assertFalse(harness.ppd.action_enabled("amdgpu_dpm"))

    def test_service_start_restores_stale_side_effects_on_ac(self):
        from types import SimpleNamespace
        from tm2119_power.side_effects import (
            PpdActionController,
            RefreshController,
            SideEffectCoordinator,
        )

        class FakeGdctl:
            def __init__(self):
                self.commands = []

            def run(self, args, timeout=10):
                self.commands.append(list(args))
                if args == ["show"]:
                    stdout = (
                        "Monitors:\nMonitor eDP-1 (Built-in display)\n"
                        "Current mode\n2880x1800@90.001\n"
                        "Logical monitors:\nPosition: (0, 0)\nScale: 1.666\n"
                        "Transform: normal\nPrimary: yes\n"
                    )
                elif args == ["show", "--modes"]:
                    stdout = (
                        "Monitors:\nMonitor eDP-1 (Built-in display)\n"
                        "Modes:\n2880x1800@90.001\n2880x1800@60.001\n"
                    )
                else:
                    stdout = ""
                return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.runtime_store.save({
            "refresh": {
                "active": True,
                "connector": "eDP-1",
                "prior_mode": "2880x1800@90.001",
                "target_mode": "2880x1800@60.001",
                "layout": {"scale": "1.666", "transform": "normal", "x": 0, "y": 0, "primary": True},
            }
        })
        runner = FakeGdctl()
        refresh = RefreshController(runner, harness.runtime_store)
        harness.core.side_effects = SideEffectCoordinator(
            refresh=refresh,
            brightness=StubSideEffect(),
            usb=StubSideEffect(),
            xray=StubSideEffect(),
            ppd_action=PpdActionController(harness.ppd, harness.conflict_store),
        )
        harness.initialize()
        set_commands = [cmd for cmd in runner.commands if cmd and cmd[0] == "set"]
        self.assertEqual(len(set_commands), 1)
        self.assertIn("2880x1800@90.001", set_commands[0])
        self.assertNotIn("refresh", harness.runtime_store.load())


class DaemonRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temporary.cleanup()

    def test_ppd_refresh_failure_skips_mutations_and_recovers_without_manual_detection(self):
        scheduled = []
        harness = DaemonHarness(
            self,
            selected_base="balanced",
            on_ac=True,
            schedule_reconcile=scheduled.append,
        )
        harness.initialize()
        scheduled.clear()
        harness.ppd_raw.get_all_error = RuntimeError("ppd unavailable")
        snapshot = harness.core.reconcile(reason="ppd-refresh-fail")
        self.assertTrue(snapshot["ppd_error"])
        self.assertFalse(harness.core.ppd_synced)
        self.assertEqual(scheduled, ["ppd-retry"])

        # Simulate a GNOME profile change while PPD refresh is unavailable.
        harness.ppd_raw.force_gnome_profile("performance")
        mutations_before = list(harness.ppd_raw.method_calls)
        sets_before = list(harness.ppd_raw.set_calls)
        harness.core.reconcile(reason="ppd-refresh-fail-again")
        self.assertEqual(harness.ppd_raw.method_calls, mutations_before)
        self.assertEqual(harness.ppd_raw.set_calls, sets_before)
        self.assertNotEqual(harness.core.engine.base_profile, "performance")
        self.assertEqual(scheduled, ["ppd-retry"])

        # Recovery resynchronises baselines instead of reporting a GNOME manual change.
        harness.ppd_raw.get_all_error = None
        snapshot = harness.core.reconcile(reason="ppd-recovered")
        self.assertIsNone(snapshot["ppd_error"])
        self.assertTrue(harness.core.ppd_synced)
        self.assertNotIn(("performance", "GNOME"), harness.backend.osds)
        self.assertEqual(harness.core.engine.base_profile, "balanced")
        self.assertEqual(harness.ppd_raw.selected_base, "balanced")

    def test_successful_reconcile_clears_previous_error(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=False)
        harness.initialize()
        harness.backend.apply_error = RuntimeError("EC write failed")
        snapshot = harness.set_battery(True)
        self.assertIn("hardware apply failed", snapshot["last_error"])
        harness.backend.apply_error = None
        snapshot = harness.core.reconcile(reason="recovered")
        self.assertIsNone(snapshot["last_error"])
        self.assertIn("balanced", harness.backend.applied)

    def test_gnome_manual_releases_own_hold_before_clearing_tracking(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertTrue(harness.ppd.own_hold_present())
        original_release = harness.ppd.release_profile
        attempts = {"count": 0}

        def flaky_release(cookie=None):
            attempts["count"] += 1
            if attempts["count"] == 1:
                return False
            return original_release(cookie)

        harness.ppd.release_profile = flaky_release
        snapshot = harness.core.reconcile(
            manual_request=("balanced", "gnome"), reason="gnome-manual"
        )
        self.assertEqual(attempts["count"], 1)
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertIsNotNone(harness.ppd.own_cookie)
        self.assertTrue(harness.core.engine.own_hold_active)
        self.assertIn("release", snapshot["last_error"])

        snapshot = harness.core.reconcile(reason="retry-release")
        self.assertEqual(attempts["count"], 2)
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertIsNone(harness.ppd.own_cookie)
        self.assertFalse(harness.core.engine.own_hold_active)
        self.assertIsNone(snapshot["last_error"])

    def test_release_refresh_failure_does_not_skip_write_or_fake_manual(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        original_get_all = harness.ppd_raw.get_all
        calls = {"count": 0}

        def flaky_get_all(interface):
            calls["count"] += 1
            # Second refresh is release_profile's post-release read.
            if calls["count"] == 2:
                raise RuntimeError("refresh after release failed")
            return original_get_all(interface)

        harness.ppd_raw.get_all = flaky_get_all
        harness.core.reconcile(
            manual_request=("balanced", "gnome"), reason="gnome-manual"
        )
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertEqual(harness.ppd_raw.selected_base, "balanced")
        self.assertIn(
            ("org.freedesktop.UPower.PowerProfiles", "ActiveProfile", "balanced"),
            harness.ppd_raw.set_calls,
        )
        gnome_osds_before = harness.backend.osds.count(("balanced", "GNOME"))
        snapshot = harness.core.reconcile(reason="after-release-recovery")
        self.assertIsNone(snapshot["ppd_error"])
        self.assertIsNone(snapshot["last_error"])
        self.assertEqual(
            harness.backend.osds.count(("balanced", "GNOME")), gnome_osds_before
        )

    def test_mark_ppd_unavailable_clears_cached_hold_state(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.set_game(True)
        harness.initialize()
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertTrue(harness.core.engine.own_hold_active)
        harness.ppd_raw.add_external_hold("power-saver")
        harness.core.reconcile(reason="external-hold")
        harness.core.mark_ppd_unavailable()
        self.assertFalse(harness.core.ppd_available)
        self.assertFalse(harness.core.ppd_synced)
        self.assertFalse(harness.core.engine.own_hold_active)
        self.assertEqual(harness.core.engine.external_holds, ())
        self.assertIsNone(harness.core._prev_active_profile)
        self.assertFalse(harness.core._prev_own_hold)
        self.assertEqual(harness.core._prev_external_holds, ())
        self.assertIsNone(harness.core._last_ppd_base_write)
        self.assertFalse(harness.ppd.own_hold_present())
        self.assertIsNone(harness.ppd.active_profile)

    def test_hotkey_wait_expires_when_stnm_reads_raise_past_deadline(self):
        harness = DaemonHarness(self, selected_base="balanced", on_ac=True)
        harness.initialize()
        self.assertTrue(harness.core.handle_wmi_notification())
        harness.backend.stnm_error = RuntimeError("ACPI read failed")
        harness.clock["now"] = 0.1
        self.assertFalse(harness.core.check_hotkey_wait())
        self.assertTrue(harness.core.hotkey_waiting)
        harness.clock["now"] = 2.1
        self.assertFalse(harness.core.check_hotkey_wait())
        self.assertFalse(harness.core.hotkey_waiting)
        harness.backend.stnm_error = None
        harness.backend.stnm = PROFILE_TO_STNM["performance"]
        self.assertTrue(harness.core.poll_ec())
        self.assertEqual(harness.backend.applied, ["performance"])

    def test_first_ec_read_after_startup_failure_applies_policy(self):
        harness = DaemonHarness(
            self, selected_base="balanced", on_ac=True, initial_hardware="power-saver"
        )
        harness.backend.stnm_error = RuntimeError("startup ACPI failed")
        snapshot = harness.initialize()
        self.assertIsNone(harness.core._last_stnm)
        self.assertEqual(harness.backend.applied, [])
        self.assertEqual(snapshot["effective_profile"], "balanced")

        harness.backend.stnm_error = None
        self.assertTrue(harness.core.poll_ec())
        self.assertEqual(harness.backend.applied, ["balanced"])
        self.assertEqual(harness.core._last_stnm, PROFILE_TO_STNM["balanced"])
        self.assertEqual(harness.core.last_effective, "balanced")
        self.assertEqual(harness.core.last_status["reason"], "ec-initial")


if __name__ == "__main__":
    unittest.main()
