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


class FakeFullscreenSensor:
    def __init__(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        self.state = FocusedWindowState(False, 0, "")
        self.error = None
        self.calls = 0
        self.timeouts = []
        self.block_event = None
        self.started_event = None

    def read(self, timeout=None):
        self.calls += 1
        self.timeouts.append(timeout)
        if self.started_event is not None:
            self.started_event.set()
        if self.block_event is not None:
            self.block_event.wait(5.0)
        if self.error is not None:
            raise self.error
        return self.state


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

    def set_optimizulina_state(self, **kwargs):
        self.optimizulina_state = kwargs

    def status(self):
        return self.status_value


class DaemonHarness:
    def __init__(self, testcase, *, config=None, selected_base="balanced",
                 on_ac=True, percentage=80.0, initial_hardware=None,
                 actions_enabled=False, schedule_reconcile=None,
                 fullscreen_sensor=None, scope_resolver=None,
                 sensor_poll_interval=0.75, sensor_timeout=0.8,
                 layout_recheck_interval=2.0):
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
            fullscreen_sensor=fullscreen_sensor,
            scope_resolver=scope_resolver,
            sensor_poll_interval=sensor_poll_interval,
            sensor_timeout=sensor_timeout,
            layout_recheck_interval=layout_recheck_interval,
        )

    def initialize(self):
        return self.core.initialize()

    def set_game(self, active, app_ids=("123",), uids=(1000,), pids=(1,),
                 scopes=("app-gnome-steam-123.scope",)):
        scope_list = tuple(scopes) if active else ()
        self.scanner.result = SteamActivity(
            active=active,
            app_ids=tuple(app_ids) if active else (),
            pids=tuple(pids) if active else (),
            uids=tuple(uids) if active else (),
            scopes=scope_list,
            pid_scopes=tuple(
                (pid, scope_list[0]) for pid in pids
            ) if active and scope_list else (),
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
                if args == ["show", "-p"]:
                    stdout = (
                        "Monitors:\nMonitor eDP-1 (Built-in display)\n"
                        "Current mode\n2880x1800@90.001\n"
                        "Properties: (2)\n"
                        "color-mode ⇒  bt2100\n"
                        "rgb-range ⇒  auto\n"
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
        self.assertEqual(
            set_commands[0][set_commands[0].index("--color-mode") + 1],
            "bt2100",
        )
        self.assertEqual(
            set_commands[0][set_commands[0].index("--rgb-range") + 1],
            "auto",
        )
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



class _ScalingStub:
    def __init__(self):
        self.pending = False
        self.calls = []

    def reconcile(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {}

    def status(self):
        return {"active": False, "pending": False}


class OptimizulinaDaemonTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temporary.cleanup()

    def scaling_harness(self, *, config=None, sensor=None, layout=None,
                        sensor_poll_interval=0.75,
                        layout_recheck_interval=2.0):
        from tm2119_power.display_scaling import FullscreenScalingController
        from tm2119_power.side_effects import SideEffectCoordinator
        try:
            from tests.test_display_scaling import StatefulGdctl, SINGLE_LAYOUT
        except ImportError:
            from test_display_scaling import StatefulGdctl, SINGLE_LAYOUT
        sensor = sensor if sensor is not None else FakeFullscreenSensor()
        runner = StatefulGdctl(layout or SINGLE_LAYOUT)
        harness = DaemonHarness(
            self,
            config=config,
            fullscreen_sensor=sensor,
            sensor_poll_interval=sensor_poll_interval,
            layout_recheck_interval=layout_recheck_interval,
        )
        scaling = FullscreenScalingController(runner, harness.runtime_store)
        harness.core.side_effects = SideEffectCoordinator(
            refresh=_ScalingStub(),
            scaling=scaling,
            brightness=_ScalingStub(),
            usb=_ScalingStub(),
            xray=_ScalingStub(),
            ppd_action=_ScalingStub(),
        )
        harness.gdctl = runner
        harness.sensor = sensor
        return harness

    def fullscreen_game(self, harness, pid=123, scopes=("app-gnome-steam-123.scope",)):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        harness.set_game(True, pids=(pid,), scopes=scopes)
        harness.sensor.state = FocusedWindowState(True, pid, "game.exe")

    def use_gdctl_layout(self, harness, layout):
        harness.gdctl.connectors = {
            connector.name: connector for connector in layout.connectors
        }
        harness.gdctl.logicals = [
            {
                "index": logical.index,
                "x": logical.x,
                "y": logical.y,
                "scale": logical.scale,
                "transform": logical.transform,
                "primary": logical.primary,
                "connectors": list(logical.connectors),
            }
            for logical in layout.logical_monitors
        ]

    def test_optimizulina_state_fullscreen_game_and_status(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        from tm2119_power.status import format_policy_status
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        opt = snapshot["optimizulina"]
        self.assertTrue(opt["active"])
        self.assertTrue(opt["fullscreen"])
        self.assertEqual(opt["game_scopes"], ["app-gnome-steam-123.scope"])
        self.assertEqual(opt["game_app_ids"], ["123"])
        self.assertEqual(opt["scaling"]["state"], "applied")
        self.assertTrue(opt["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1")
        self.assertEqual(harness.gdctl.current_color_mode(), "bt2100")
        self.assertEqual(harness.gdctl.current_rgb_range(), "auto")
        apply_command = harness.gdctl.sets()[0]
        self.assertEqual(
            apply_command[apply_command.index("--color-mode") + 1], "bt2100"
        )
        self.assertEqual(
            apply_command[apply_command.index("--rgb-range") + 1], "auto"
        )
        self.assertEqual(harness.runtime_store.load()["fullscreen_scaling"]["prior_scale"],
                         "1.6666666269302368")
        text = "\n".join(format_policy_status(snapshot))
        self.assertIn("Optimizulina: active, fullscreen [scopes: app-gnome-steam-123.scope] [app IDs: 123]", text)
        self.assertIn("Fullscreen scaling: applied (eDP-1 scale 1 from 1.6666666269302368) (policy enabled)", text)
        # Automatic policy off releases Optimizulina and restores scaling.
        harness.core.update_policy({"automatic_policy": False})
        snapshot = harness.core.last_status
        self.assertFalse(snapshot["optimizulina"]["active"])
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        self.assertEqual(snapshot["optimizulina"]["game_scopes"], [])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        self.assertEqual(harness.gdctl.current_color_mode(), "bt2100")
        self.assertEqual(harness.gdctl.current_rgb_range(), "auto")
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())
        self.assertFalse(harness.ppd.own_hold_present())

    def test_fullscreen_state_false_cases_and_switch_off(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        # Default-off switch still reports accurate fullscreen state.
        harness = self.scaling_harness()
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "inactive")
        self.assertEqual(harness.gdctl.sets(), [])
        # Windowed game: active but not fullscreen.
        harness.sensor.state = FocusedWindowState(False, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        # Fullscreen non-game/unrelated PID: not fullscreen.
        harness.sensor.state = FocusedWindowState(True, 999, "other")
        harness.core.poll_fullscreen(force=True)
        snapshot = harness.core.last_status
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        # PID mapping through /proc/<pid>/cgroup to a game scope.
        proc = Path(self.temporary.name) / "proc"
        (proc / "777").mkdir(parents=True)
        (proc / "777" / "cgroup").write_text(
            "0::/user.slice/user-1000.slice/user@1000.service/"
            "app.slice/app-gnome-steam-123.scope\n"
        )
        (proc / "778").mkdir(parents=True)
        (proc / "778" / "cgroup").write_text(
            "0::/user.slice/user-1000.slice/user@1000.service/"
            "app.slice/app-gnome-other-9.scope\n"
        )
        harness.core.proc_root = str(proc)
        harness.sensor.state = FocusedWindowState(True, 777, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertTrue(harness.core.last_status["optimizulina"]["fullscreen"])
        harness.sensor.state = FocusedWindowState(True, 778, "other")
        harness.core.poll_fullscreen(force=True)
        self.assertFalse(harness.core.last_status["optimizulina"]["fullscreen"])

    def test_game_exit_and_focus_loss_restore_scaling(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        self.fullscreen_game(harness)
        harness.initialize()
        self.assertEqual(harness.gdctl.current_scale(), "1")
        # Alt-tab/windowed: restore while the game keeps running.
        harness.sensor.state = FocusedWindowState(False, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())
        # Refocus/fullscreen again re-applies.
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertEqual(harness.gdctl.current_scale(), "1")
        # Game exits after grace: scaling is restored and state released.
        harness.set_game(False)
        harness.clock["now"] = 1.0
        self.assertFalse(harness.core.poll_activity())
        harness.clock["now"] = 4.1
        self.assertTrue(harness.core.poll_activity())
        snapshot = harness.core.last_status
        self.assertFalse(snapshot["optimizulina"]["active"])
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")

    def test_sensor_loss_restores_and_feeds_policy(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState, SensorUnavailable
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        self.fullscreen_game(harness)
        harness.initialize()
        self.assertEqual(harness.gdctl.current_scale(), "1")
        harness.sensor.error = SensorUnavailable("extension and X11 unavailable")
        with self.assertLogs("tm2119-power", level="WARNING") as captured:
            harness.core.poll_fullscreen(force=True)
        self.assertIn("Fullscreen sensor unavailable", "\n".join(captured.output))
        snapshot = harness.core.last_status
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())
        # No sensor does not block profile switching; recovery re-applies.
        harness.backend.stnm = PROFILE_TO_STNM["balanced"]
        harness.core.reconcile(reason="profile-change")
        harness.sensor.error = None
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertEqual(harness.gdctl.current_scale(), "1")

    def test_startup_fullscreen_applies_and_stop_restores(self):
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        self.fullscreen_game(harness)
        harness.initialize()
        self.assertEqual(harness.gdctl.current_scale(), "1")
        harness.core.stop()
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        snapshot = read_status_snapshot(harness.state_path)
        self.assertFalse(snapshot["service_running"])
        self.assertFalse(snapshot["optimizulina"]["active"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())

    def test_stale_scaling_state_reconciled_at_startup(self):
        from dataclasses import replace
        try:
            from tests.test_display_scaling import StatefulGdctl, SINGLE_LAYOUT
        except ImportError:
            from test_display_scaling import StatefulGdctl, SINGLE_LAYOUT
        layout_at_one = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="1.0"
            ),),
        )
        harness = self.scaling_harness(layout=layout_at_one)
        harness.runtime_store.save({"fullscreen_scaling": {
            "active": True,
            "connector": "eDP-1",
            "prior_scale": "1.6666666269302368",
            "applied_scale": "1",
        }})
        harness.initialize()
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())

    def test_scaling_failure_stays_pending_without_blocking_policy(self):
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        self.fullscreen_game(harness)
        harness.gdctl.fail_set = True
        snapshot = harness.initialize()
        # Policy switching still happened despite the scaling failure.
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.applied, ["performance"])
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        scaling = snapshot["optimizulina"]["scaling"]
        self.assertTrue(scaling["pending"])
        self.assertFalse(scaling["active"])
        self.assertEqual(scaling["state"], "pending")
        self.assertIn("apply failed", scaling["error"])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        # Retry through a normal reconcile succeeds.
        harness.gdctl.fail_set = False
        harness.core.reconcile(reason="side-effect-retry")
        snapshot = harness.core.last_status
        self.assertFalse(snapshot["optimizulina"]["scaling"]["pending"])
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1")
        # Restore failure keeps pending/error and saved state, then retries.
        harness.gdctl.fail_set = True
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        harness.sensor.state = FocusedWindowState(False, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["scaling"]["pending"])
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])
        self.assertIn("restore failed", snapshot["optimizulina"]["scaling"]["error"])
        self.assertIn("fullscreen_scaling", harness.runtime_store.load())
        harness.gdctl.fail_set = False
        harness.core.reconcile(reason="side-effect-retry")
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())

    def test_manual_override_via_daemon_is_respected(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        self.fullscreen_game(harness)
        harness.initialize()
        self.assertEqual(harness.gdctl.current_scale(), "1")
        harness.gdctl.logicals[0]["scale"] = "1.25"
        before = len(harness.gdctl.sets())
        harness.core.reconcile(reason="test")
        snapshot = harness.core.last_status
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "overridden")
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.25")
        self.assertEqual(len(harness.gdctl.sets()), before)
        # Losing fullscreen clears the override; a new session may apply again.
        harness.sensor.state = FocusedWindowState(False, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())
        self.assertEqual(harness.gdctl.current_scale(), "1.25")
        harness.gdctl.logicals[0]["scale"] = "1.6666666269302368"
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertEqual(harness.gdctl.current_scale(), "1")

    def test_polling_budget_idle_and_active_interval(self):
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        # Idle daemon does not poll the sensor at all.
        idle = self.scaling_harness()
        idle.initialize()
        self.assertEqual(idle.sensor.calls, 0)
        for _ in range(5):
            idle.clock["now"] += 1.0
            idle.core.poll_fullscreen()
        self.assertEqual(idle.sensor.calls, 0)
        # Active game polls at a bounded interval even with the switch off.
        harness = self.scaling_harness(sensor_poll_interval=0.75)
        harness.set_game(True, pids=(123,))
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.initialize()
        self.assertEqual(harness.sensor.calls, 1)
        self.assertTrue(harness.sensor.timeouts[-1] <= 0.8)
        harness.clock["now"] = 0.5
        harness.core.poll_fullscreen()
        self.assertEqual(harness.sensor.calls, 1)
        harness.clock["now"] = 0.8
        harness.core.poll_fullscreen()
        self.assertEqual(harness.sensor.calls, 2)
        self.assertTrue(harness.core.last_status["optimizulina"]["fullscreen"])
        # No scaling write happened with the default-off switch.
        self.assertEqual(harness.gdctl.sets(), [])

    def test_async_hung_sensor_does_not_block_or_overlap(self):
        import threading
        import time
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        harness.set_game(True, pids=(123,))
        harness.sensor.state = FocusedWindowState(False, 123, "game.exe")
        harness.initialize()
        calls_after_startup = harness.sensor.calls
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.sensor.block_event = threading.Event()
        harness.sensor.started_event = threading.Event()
        harness.core._sensor_async = True
        started = time.monotonic()
        self.assertFalse(harness.core.poll_fullscreen(force=True))
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(harness.sensor.started_event.wait(1.0))
        # A second poll while the first is still in flight never overlaps.
        self.assertFalse(harness.core.poll_fullscreen(force=True))
        self.assertEqual(harness.sensor.calls, calls_after_startup + 1)
        # Policy handling continues while the sensor thread is stuck.
        started = time.monotonic()
        harness.set_battery(True)
        self.assertLess(time.monotonic() - started, 0.5)
        harness.sensor.block_event.set()
        for _ in range(100):
            harness.clock["now"] += 0.5
            harness.core.poll_fullscreen()
            if harness.core.last_status["optimizulina"]["fullscreen"]:
                break
            time.sleep(0.01)
        self.assertTrue(harness.core.last_status["optimizulina"]["fullscreen"])
        self.assertEqual(harness.gdctl.current_scale(), "1")
        self.assertEqual(harness.sensor.calls, calls_after_startup + 1)
        self.assertTrue(all(timeout <= 0.8 for timeout in harness.sensor.timeouts))

    def test_synchronous_sensor_timeout_logs_and_continues(self):
        import subprocess
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        harness.set_game(True, pids=(123,))
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.sensor.error = subprocess.TimeoutExpired(["gdbus"], 0.8)
        with self.assertLogs("tm2119-power", level="WARNING") as captured:
            snapshot = harness.initialize()
        self.assertIn("Fullscreen sensor unavailable", "\n".join(captured.output))
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])
        self.assertEqual(harness.gdctl.sets(), [])
        # Profile switching still works.
        self.assertEqual(harness.backend.applied, ["performance"])
        harness.backend.stnm = PROFILE_TO_STNM["balanced"]
        harness.core.reconcile(reason="after-sensor-timeout")
        self.assertTrue(harness.core.last_status["optimizulina"]["active"])


    def test_real_unified_scanner_launcher_game_holds_and_inhibits_with_uid(self):
        from tm2119_power.activity import SteamActivityTracker, UnifiedGameScanner
        root = Path(self.temporary.name)
        cgroup = root / "cgroup"
        proc = root / "proc"
        app_slice = (
            cgroup
            / "user.slice"
            / "user-1000.slice"
            / "user@1000.service"
            / "app.slice"
        )
        app_slice.mkdir(parents=True)
        proc.mkdir(parents=True)
        scope = app_slice / "app-gnome-lutris-1.scope"
        scope.mkdir()
        (scope / "cgroup.procs").write_text("777\n")
        proc_dir = proc / "777"
        proc_dir.mkdir()
        (proc_dir / "comm").write_text("lutris\n")
        (proc_dir / "cmdline").write_bytes(b"/usr/bin/lutris\0")
        (proc_dir / "environ").write_bytes(b"")
        (proc_dir / "cgroup").write_text(
            "0::/user.slice/user-1000.slice/user@1000.service/"
            "app.slice/app-gnome-lutris-1.scope\n"
        )
        conf = root / "dmem-priority.conf"
        conf.write_text("")
        scanner = UnifiedGameScanner(cgroup, proc, settings_path=conf)
        harness = DaemonHarness(self)
        tracker = SteamActivityTracker(
            scanner, grace_seconds=3.0, clock=lambda: harness.clock["now"]
        )
        harness.core.steam_scanner = scanner
        harness.core.steam_tracker = tracker
        snapshot = harness.initialize()
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertEqual(
            snapshot["optimizulina"]["game_scopes"],
            ["app-gnome-lutris-1.scope"],
        )
        self.assertEqual(snapshot["optimizulina"]["game_app_ids"], [])
        self.assertEqual(snapshot["activity"]["game_scopes"], ["app-gnome-lutris-1.scope"])
        self.assertTrue(harness.ppd.own_hold_present())
        self.assertEqual(harness.backend.applied, ["performance"])
        self.assertTrue(harness.inhibition.active)
        self.assertIn(1000, harness.inhibition_client.acquired)
        self.assertFalse(snapshot["optimizulina"]["fullscreen"])

    def test_multi_monitor_daemon_reports_fullscreen_but_skips_scaling(self):
        try:
            from tests.test_display_scaling import MULTI_LAYOUT
        except ImportError:
            from test_display_scaling import MULTI_LAYOUT
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True),
            layout=MULTI_LAYOUT,
        )
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.sets(), [])

    def test_layout_change_during_fullscreen_is_re_evaluated_at_bounded_interval(self):
        try:
            from tests.test_display_scaling import (
                MULTI_LAYOUT, SINGLE_LAYOUT,
            )
        except ImportError:
            from test_display_scaling import MULTI_LAYOUT, SINGLE_LAYOUT
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True),
            layout=MULTI_LAYOUT,
        )
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.sets(), [])
        applied_before = list(harness.backend.applied)
        osds_before = list(harness.backend.osds)
        self.assertEqual(applied_before, ["performance"])
        # External monitor unplugged mid-game: layout becomes single built-in
        # while the focused fullscreen game keeps running.
        harness.gdctl.connectors = {
            connector.name: connector for connector in SINGLE_LAYOUT.connectors
        }
        harness.gdctl.logicals = [
            {
                "index": logical.index,
                "x": logical.x,
                "y": logical.y,
                "scale": logical.scale,
                "transform": logical.transform,
                "primary": logical.primary,
                "connectors": list(logical.connectors),
            }
            for logical in SINGLE_LAYOUT.logical_monitors
        ]
        harness.gdctl.commands.clear()
        harness.clock["now"] = 1.5
        harness.core.poll_fullscreen()
        self.assertEqual(harness.gdctl.sets(), [])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        # At the bounded re-check interval the daemon re-evaluates the layout
        # and applies scale 1 without waiting for another event.
        harness.clock["now"] = 2.0
        harness.core.poll_fullscreen()
        snapshot = harness.core.last_status
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "applied")
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1")
        self.assertEqual(len(harness.gdctl.sets()), 1)
        self.assertEqual(harness.backend.applied, applied_before)
        self.assertEqual(harness.backend.osds, osds_before)
        # Re-checking unchanged state performs a bounded layout read only: no
        # extra profile apply, OSD, or display write.
        harness.gdctl.commands.clear()
        harness.clock["now"] = 4.0
        harness.core.poll_fullscreen()
        self.assertEqual(harness.gdctl.sets(), [])
        self.assertTrue(harness.gdctl.commands)
        self.assertTrue(
            all(command[0] == "show" for command in harness.gdctl.commands)
        )
        self.assertEqual(harness.backend.applied, applied_before)
        self.assertEqual(harness.backend.osds, osds_before)
        self.assertEqual(harness.gdctl.current_scale(), "1")
        # Turning the switch off restores the prior scale and stops layout
        # re-checking; a later poll invokes no display helper.
        harness.core.update_policy({"game_disable_fractional_scaling": False})
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        harness.gdctl.commands.clear()
        harness.clock["now"] = 8.0
        harness.core.poll_fullscreen()
        self.assertEqual(harness.gdctl.commands, [])
        self.assertEqual(harness.gdctl.sets(), [])
        # Idle daemon with the switch on spawns neither sensor nor gdctl calls.
        idle = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True)
        )
        idle.initialize()
        idle.gdctl.commands.clear()
        for step in range(1, 6):
            idle.clock["now"] = float(step) * 2.0
            idle.core.poll_fullscreen()
        self.assertEqual(idle.sensor.calls, 0)
        self.assertEqual(idle.gdctl.commands, [])

    def test_integer_initial_scale_manual_change_is_respected_by_recheck(self):
        from dataclasses import replace
        from tm2119_power.fullscreen_sensor import FocusedWindowState
        try:
            from tests.test_display_scaling import SINGLE_LAYOUT
        except ImportError:
            from test_display_scaling import SINGLE_LAYOUT
        layout_at_two = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="2.0"
            ),),
        )
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True),
            layout=layout_at_two,
        )
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "2.0")
        self.assertEqual(harness.gdctl.sets(), [])
        # The user changes the built-in scale manually while the fullscreen game
        # stays active; scaling was inactive because the session began at 2.0.
        harness.gdctl.logicals[0]["scale"] = "1.5"
        harness.clock["now"] = 2.0
        harness.core.poll_fullscreen()
        snapshot = harness.core.last_status
        scaling = snapshot["optimizulina"]["scaling"]
        self.assertEqual(scaling["state"], "overridden")
        self.assertFalse(scaling["active"])
        self.assertFalse(scaling["pending"])
        self.assertEqual(harness.gdctl.current_scale(), "1.5")
        self.assertEqual(harness.gdctl.sets(), [])
        saved = harness.runtime_store.load()["fullscreen_scaling"]
        self.assertFalse(saved["active"])
        self.assertTrue(saved["overridden"])
        self.assertEqual(saved["connector"], "eDP-1")
        self.assertEqual(saved["prior_scale"], "2.0")
        # Later re-checks stay latched and never rewrite the manual scale.
        harness.clock["now"] = 4.0
        harness.core.poll_fullscreen()
        self.assertEqual(harness.gdctl.current_scale(), "1.5")
        self.assertEqual(harness.gdctl.sets(), [])
        snapshot = harness.core.last_status
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "overridden")
        self.assertEqual(snapshot["reason"], "fullscreen-layout-recheck")
        # Losing fullscreen resets the session baseline and clears the latch; a
        # later fullscreen session applies scale 1 normally.
        harness.sensor.state = FocusedWindowState(False, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())
        self.assertEqual(harness.gdctl.current_scale(), "1.5")
        harness.gdctl.logicals[0]["scale"] = "1.6666666269302368"
        harness.sensor.state = FocusedWindowState(True, 123, "game.exe")
        harness.core.poll_fullscreen(force=True)
        self.assertEqual(harness.gdctl.current_scale(), "1")
        snapshot = harness.core.last_status
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "applied")
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])

    def test_multi_monitor_manual_change_then_unplug_is_respected(self):
        from dataclasses import replace
        try:
            from tests.test_display_scaling import MULTI_LAYOUT, SINGLE_LAYOUT
        except ImportError:
            from test_display_scaling import MULTI_LAYOUT, SINGLE_LAYOUT
        harness = self.scaling_harness(
            config=PolicyConfig(game_disable_fractional_scaling=True),
            layout=MULTI_LAYOUT,
        )
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.sets(), [])
        # On the multi-monitor session the user changes the built-in scale.
        for logical in harness.gdctl.logicals:
            if "eDP-1" in logical["connectors"]:
                logical["scale"] = "1.25"
        harness.clock["now"] = 2.0
        harness.core.poll_fullscreen()
        snapshot = harness.core.last_status
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "overridden")
        self.assertEqual(harness.gdctl.current_scale(), "1.25")
        self.assertEqual(harness.gdctl.sets(), [])
        # Unplugging the external monitor leaves a single built-in layout with
        # the user's manual scale; the latched override still prevents scale 1.
        manual_single = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="1.25"
            ),),
        )
        self.use_gdctl_layout(harness, manual_single)
        harness.gdctl.commands.clear()
        harness.clock["now"] = 4.0
        harness.core.poll_fullscreen()
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "overridden")
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.25")
        self.assertEqual(harness.gdctl.sets(), [])
        self.assertEqual(harness.gdctl.commands, [])
        # Disabling the switch clears the latch/baseline; enabling it on the
        # single-built-in layout applies scale 1 normally.
        harness.core.update_policy({"game_disable_fractional_scaling": False})
        snapshot = harness.core.last_status
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "inactive")
        self.assertNotIn("fullscreen_scaling", harness.runtime_store.load())
        harness.gdctl.logicals[0]["scale"] = "1.6666666269302368"
        harness.gdctl.commands.clear()
        harness.core.update_policy({"game_disable_fractional_scaling": True})
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertEqual(snapshot["optimizulina"]["scaling"]["state"], "applied")
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1")
        self.assertEqual(len(harness.gdctl.sets()), 1)

    def test_policy_or_switch_enabled_mid_game_applies_scaling(self):
        harness = self.scaling_harness(
            config=PolicyConfig(
                automatic_policy=False,
                game_disable_fractional_scaling=True,
            )
        )
        self.fullscreen_game(harness)
        snapshot = harness.initialize()
        self.assertFalse(snapshot["optimizulina"]["active"])
        self.assertEqual(harness.gdctl.sets(), [])
        harness.core.update_policy({"automatic_policy": True})
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["active"])
        self.assertTrue(snapshot["optimizulina"]["fullscreen"])
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1")
        # Mid-game switch off restores; switch on re-applies.
        harness.gdctl.commands.clear()
        harness.core.update_policy({"game_disable_fractional_scaling": False})
        snapshot = harness.core.last_status
        self.assertFalse(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1.6666666269302368")
        harness.core.update_policy({"game_disable_fractional_scaling": True})
        snapshot = harness.core.last_status
        self.assertTrue(snapshot["optimizulina"]["scaling"]["active"])
        self.assertEqual(harness.gdctl.current_scale(), "1")

if __name__ == "__main__":
    unittest.main()
