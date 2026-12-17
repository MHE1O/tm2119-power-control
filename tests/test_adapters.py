import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.adapters import (
    APPLICATION_ID,
    DISPLAY_DEVICE_PATH,
    PPDClient,
    UPowerClient,
    parse_holds,
    parse_ppd_properties,
)


class FakePPDRaw:
    def __init__(self, active="balanced", holds=None, actions_info=None):
        self.selected_base = active
        self.holds = list(holds or [])
        self.props = {
            "ActiveProfile": active,
            "ActiveProfileHolds": self.holds,
            "Actions": [],
            "ActionsInfo": actions_info or [
                {"Name": "amdgpu_dpm", "Description": "DPM", "Enabled": False},
                {"Name": "amdgpu_panel_power", "Description": "Panel", "Enabled": False},
            ],
        }
        self.set_calls = []
        self.method_calls = []
        self.next_cookie = 1
        self._recompute()

    def _recompute(self):
        profiles = {hold["Profile"] for hold in self.holds}
        if "power-saver" in profiles:
            self.props["ActiveProfile"] = "power-saver"
        elif "performance" in profiles:
            self.props["ActiveProfile"] = "performance"
        else:
            self.props["ActiveProfile"] = self.selected_base
        self.props["ActiveProfileHolds"] = copy.deepcopy(self.holds)

    def get_all(self, interface):
        return copy.deepcopy(self.props)

    def set_property(self, interface, name, value):
        self.set_calls.append((interface, name, value))
        if name == "ActiveProfile":
            if value == self.props["ActiveProfile"]:
                return
            self.selected_base = value
            self.holds = []
            self._recompute()

    def call_method(self, interface, method, *args):
        self.method_calls.append((interface, method, args))
        if method == "HoldProfile":
            profile, reason, application_id = args
            cookie = self.next_cookie
            self.next_cookie += 1
            self.holds.append({
                "Profile": profile,
                "Reason": reason,
                "ApplicationId": application_id,
            })
            self._recompute()
            return cookie
        if method == "ReleaseProfile":
            cookie = args[0]
            if cookie != 1:
                raise RuntimeError("bad cookie")
            self.holds = [
                hold for hold in self.holds
                if hold["ApplicationId"] != APPLICATION_ID
            ]
            self._recompute()
            return None
        if method == "SetActionEnabled":
            action, enabled = args
            for entry in self.props["ActionsInfo"]:
                if entry["Name"] == action:
                    entry["Enabled"] = bool(enabled)
            return None
        raise RuntimeError(f"unknown method {method}")


class PPDClientTests(unittest.TestCase):
    def test_parse_properties_and_hold_classification(self):
        raw = FakePPDRaw(
            active="performance",
            holds=[
                {"ApplicationId": APPLICATION_ID, "Profile": "performance", "Reason": "game"},
                {"ApplicationId": "other-app", "Profile": "power-saver", "Reason": "ext"},
            ],
        )
        state = parse_ppd_properties(raw.get_all(""))
        # power-saver hold takes precedence over performance.
        self.assertEqual(state.active_profile, "power-saver")
        self.assertEqual(len(state.holds), 2)
        self.assertEqual(state.own_holds(), (
            {"application_id": APPLICATION_ID, "profile": "performance", "reason": "game"},
        ))
        self.assertEqual(state.external_holds(), (
            {"application_id": "other-app", "profile": "power-saver", "reason": "ext"},
        ))

    def test_set_active_profile_is_noop_when_effective_matches(self):
        raw = FakePPDRaw(active="balanced")
        client = PPDClient(raw)
        client.refresh()

        self.assertFalse(client.set_active_profile("balanced"))
        self.assertEqual(raw.set_calls, [])

        self.assertTrue(client.set_active_profile("performance"))
        self.assertEqual(raw.set_calls, [
            ("org.freedesktop.UPower.PowerProfiles", "ActiveProfile", "performance")
        ])
        self.assertEqual(client.active_profile, "performance")

    def test_set_active_profile_releases_holds_when_different(self):
        raw = FakePPDRaw(active="balanced")
        client = PPDClient(raw)
        client.refresh()
        cookie = client.hold_profile("performance", "Steam game active", APPLICATION_ID)
        self.assertEqual(cookie, 1)
        self.assertEqual(client.active_profile, "performance")
        self.assertTrue(client.own_hold_present())

        self.assertTrue(client.set_active_profile("power-saver"))
        self.assertFalse(client.own_hold_present())
        self.assertEqual(client.active_profile, "power-saver")
        self.assertEqual(client.active_holds if False else client.state.holds, ())

    def test_hold_and_release_use_application_id_and_cookie(self):
        raw = FakePPDRaw(active="balanced")
        client = PPDClient(raw)
        client.refresh()
        cookie = client.hold_profile("performance", "Steam game active", APPLICATION_ID)
        self.assertEqual(raw.method_calls[-1], (
            "org.freedesktop.UPower.PowerProfiles",
            "HoldProfile",
            ("performance", "Steam game active", APPLICATION_ID),
        ))
        self.assertEqual(client.external_holds(), ())
        self.assertTrue(client.release_profile(cookie))
        self.assertEqual(raw.method_calls[-1][1], "ReleaseProfile")
        self.assertFalse(client.own_hold_present())
        self.assertEqual(client.active_profile, "balanced")

    def test_release_profile_marks_active_unknown_when_refresh_fails(self):
        raw = FakePPDRaw(active="balanced")
        client = PPDClient(raw)
        client.refresh()
        cookie = client.hold_profile("performance", "Steam game active", APPLICATION_ID)
        self.assertEqual(client.active_profile, "performance")

        def failing_get_all(interface):
            raise RuntimeError("PPD restarting")

        raw.get_all = failing_get_all
        self.assertTrue(client.release_profile(cookie))
        self.assertFalse(client.own_hold_present())
        self.assertIsNone(client.active_profile)
        self.assertIsNone(client.own_cookie)

    def test_properties_changed_signal_updates_state_and_callback(self):
        raw = FakePPDRaw(active="balanced")
        client = PPDClient(raw)
        client.refresh()
        callbacks = []
        client.set_callback(lambda c: callbacks.append(c.active_profile))
        client.apply_properties_changed(
            "org.freedesktop.UPower.PowerProfiles",
            {
                "ActiveProfile": "power-saver",
                "ActiveProfileHolds": [
                    {"ApplicationId": "other", "Profile": "power-saver", "Reason": "ext"}
                ],
            },
            [],
        )
        self.assertEqual(client.active_profile, "power-saver")
        self.assertEqual(client.external_holds()[0]["application_id"], "other")
        self.assertEqual(callbacks, ["power-saver"])
        # Unrelated interface is ignored.
        client.apply_properties_changed("org.freedesktop.DBus.Properties", {"ActiveProfile": "performance"})
        self.assertEqual(client.active_profile, "power-saver")

    def test_action_enabled_management(self):
        raw = FakePPDRaw()
        client = PPDClient(raw)
        client.refresh()
        self.assertFalse(client.action_enabled("amdgpu_dpm"))
        client.set_action_enabled("amdgpu_dpm", True)
        self.assertTrue(client.action_enabled("amdgpu_dpm"))
        self.assertEqual(raw.method_calls[-1], (
            "org.freedesktop.UPower.PowerProfiles",
            "SetActionEnabled",
            ("amdgpu_dpm", True),
        ))
        self.assertIsNone(client.action_enabled("missing_action"))


class FakeUPowerRaw:
    def __init__(self):
        self.devices = {
            "/org/freedesktop/UPower/devices/line_power_ACAD": {
                "Type": 1,
                "Online": True,
            },
            "/org/freedesktop/UPower/devices/battery_BAT0": {
                "Type": 2,
                "Percentage": 50.0,
            },
            DISPLAY_DEVICE_PATH: {
                "Type": 2,
                "Percentage": 68.0,
                "State": 2,
                "Online": False,
            },
        }
        self.order = [
            "/org/freedesktop/UPower/devices/line_power_ACAD",
            "/org/freedesktop/UPower/devices/battery_BAT0",
        ]

    def enumerate_devices(self):
        return list(self.order)

    def get_all(self, path, interface):
        return copy.deepcopy(self.devices[path])


class UPowerClientTests(unittest.TestCase):
    def test_derives_ac_battery_percentage_and_state(self):
        raw = FakeUPowerRaw()
        client = UPowerClient(raw)
        state = client.refresh()
        self.assertTrue(state.on_ac)
        self.assertEqual(state.power_source, "ac")
        self.assertEqual(state.percentage, 68.0)
        self.assertEqual(state.battery_state, "discharging")
        self.assertEqual(state.line_power_paths,
                         ("/org/freedesktop/UPower/devices/line_power_ACAD",))

    def test_signal_changes_online_and_battery_state(self):
        raw = FakeUPowerRaw()
        client = UPowerClient(raw)
        client.refresh()
        callback = []
        client.set_callback(lambda c: callback.append(c.state.on_ac))
        client.on_properties_changed(
            "/org/freedesktop/UPower/devices/line_power_ACAD",
            "org.freedesktop.UPower.Device",
            {"Online": False},
        )
        self.assertFalse(client.state.on_ac)
        self.assertEqual(client.state.power_source, "battery")
        self.assertEqual(callback, [False])
        client.on_properties_changed(
            DISPLAY_DEVICE_PATH,
            "org.freedesktop.UPower.Device",
            {"Percentage": 15.0, "State": 1},
        )
        self.assertEqual(client.state.percentage, 15.0)
        self.assertEqual(client.state.battery_state, "charging")

    def test_multiple_line_power_devices_any_online_means_ac(self):
        raw = FakeUPowerRaw()
        raw.order.append("/org/freedesktop/UPower/devices/line_power_USB")
        raw.devices["/org/freedesktop/UPower/devices/line_power_USB"] = {
            "Type": 1,
            "Online": False,
        }
        client = UPowerClient(raw)
        state = client.refresh()
        self.assertTrue(state.on_ac)
        raw.devices["/org/freedesktop/UPower/devices/line_power_ACAD"]["Online"] = False
        client.on_properties_changed(
            "/org/freedesktop/UPower/devices/line_power_ACAD",
            "org.freedesktop.UPower.Device",
            {"Online": False},
        )
        self.assertFalse(client.state.on_ac)

    def test_parse_holds_ignores_invalid_entries(self):
        holds = parse_holds([
            {"ApplicationId": "a", "Profile": "balanced", "Reason": "bad"},
            {"ApplicationId": "b", "Profile": "performance", "Reason": "ok"},
        ])
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0]["application_id"], "b")


if __name__ == "__main__":
    unittest.main()
