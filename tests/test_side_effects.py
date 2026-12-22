import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import PolicyConfig
from tm2119_power.side_effects import (
    BrightnessController,
    DesktopUnavailable,
    PpdActionController,
    RefreshController,
    SideEffectCoordinator,
    UsbAutosuspendController,
    XrayTimerController,
    build_gdctl_set_args,
    choose_same_resolution_60hz,
    parse_gdctl_show,
)
from tm2119_power.state import JsonStateStore


SHOW_OUTPUT = """Monitors:
└──Monitor eDP-1 (Built-in display)
   ├──Vendor: SDC
   ├──Product: 0x416a
   ├──Current mode
   │   └──2880x1800@90.001
   │       └──Properties: (2)
   │           ├──is-current ⇒  yes
   │           └──is-preferred ⇒  yes
   ├──Preferences
       └──Backlight:
           └──value ⇒  100
   └──Properties: (7)
       ├──is-builtin ⇒  yes
       ├──color-mode ⇒  bt2100
       ├──supported-color-modes ⇒  [default, sdr-native, bt2100]
       └──rgb-range ⇒  auto

Logical monitors:
└──Logical monitor #1
   ├──Position: (0, 0)
   ├──Scale: 1.6666666269302368
   ├──Transform: normal
   ├──Primary: yes
   └──Monitors: (1)
       └──eDP-1 (Built-in display)
"""

MODES_OUTPUT = """Monitors:
└──Monitor eDP-1 (Built-in display)
   ├──Current mode
   │   └──2880x1800@90.001
   └──Modes (3)
       ├──2880x1800@90.001
       ├──2880x1800@60.001
       └──2880x1620@59.975
"""

MULTI_MONITOR_SHOW_OUTPUT = """Monitors:
├──Monitor HDMI-1 (Dell Inc. DELL U2720Q)
│   ├──Current mode
│   │   └──3840x2160@60.000
│   └──Modes (2)
│       ├──3840x2160@60.000
│       └──2560x1440@60.000
│   └──Properties: (2)
│       ├──color-mode ⇒  sdr-native
│       └──rgb-range ⇒  limited
└──Monitor eDP-1 (Built-in display)
    ├──Current mode
    │   └──2880x1800@90.001
    └──Modes (2)
        ├──2880x1800@90.001
        └──2880x1800@60.001
    └──Properties: (2)
        ├──color-mode ⇒  bt2100
        └──rgb-range ⇒  auto

Logical monitors:
├──Logical monitor #1
│   ├──Position: (2880, 0)
│   ├──Scale: 1.0
│   ├──Transform: normal
│   ├──Primary: yes
│   └──Monitors: (1)
│       └──HDMI-1 (Dell Inc. DELL U2720Q)
└──Logical monitor #2
    ├──Position: (0, 0)
    ├──Scale: 1.6666666269302368
    ├──Transform: 90
    ├──Primary: no
    └──Monitors: (1)
        └──eDP-1 (Built-in display)
"""


class FakeGdctlRunner:
    def __init__(self, fail_first=False, fail_set=False):
        self.commands = []
        self.fail_first = fail_first
        self.fail_once = fail_first
        self.fail_set = fail_set

    def run(self, args, timeout=10):
        if self.fail_once:
            self.fail_once = False
            raise DesktopUnavailable("desktop session not ready")
        self.commands.append(list(args))
        if args and args[0] == "set" and self.fail_set:
            raise DesktopUnavailable("refresh set failed")
        if args == ["show", "-p"]:
            return SimpleNamespace(returncode=0, stdout=SHOW_OUTPUT, stderr="")
        if args == ["show", "--modes"]:
            return SimpleNamespace(returncode=0, stdout=MODES_OUTPUT, stderr="")
        if args and args[0] == "set":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")


class RefreshTests(unittest.TestCase):
    def test_parse_show_and_choose_same_resolution_60hz(self):
        parsed = parse_gdctl_show(SHOW_OUTPUT)
        self.assertEqual(parsed["connector"], "eDP-1")
        self.assertEqual(parsed["current_mode"], "2880x1800@90.001")
        self.assertEqual(parsed["layout"]["scale"], "1.6666666269302368")
        self.assertEqual(parsed["layout"]["transform"], "normal")
        self.assertTrue(parsed["layout"]["primary"])
        self.assertEqual(parsed["color_mode"], "bt2100")
        self.assertEqual(parsed["rgb_range"], "auto")
        self.assertEqual(parsed["layout"]["color_mode"], "bt2100")
        self.assertEqual(parsed["layout"]["rgb_range"], "auto")
        modes = parse_gdctl_show(MODES_OUTPUT)["modes"]
        self.assertEqual(choose_same_resolution_60hz("2880x1800@90.001", modes), "2880x1800@60.001")
        self.assertIsNone(choose_same_resolution_60hz("2560x1440@90.001", modes))
        args = build_gdctl_set_args("eDP-1", "2880x1800@60.001", parsed["layout"])
        self.assertIn("--logical-monitor", args)
        self.assertIn("--scale", args)
        self.assertIn("--transform", args)
        self.assertIn("--primary", args)
        mode_index = args.index("--mode")
        self.assertEqual(
            args[mode_index:mode_index + 6],
            ["--mode", "2880x1800@60.001", "--color-mode", "bt2100",
             "--rgb-range", "auto"],
        )

    def test_parse_show_selects_only_builtin_monitor_and_logical_block(self):
        parsed = parse_gdctl_show(MULTI_MONITOR_SHOW_OUTPUT)
        self.assertEqual(parsed["connector"], "eDP-1")
        self.assertEqual(parsed["current_mode"], "2880x1800@90.001")
        self.assertEqual(parsed["modes"], ["2880x1800@90.001", "2880x1800@60.001"])
        self.assertEqual(parsed["layout"]["scale"], "1.6666666269302368")
        self.assertEqual(parsed["layout"]["transform"], "90")
        self.assertEqual(parsed["layout"]["x"], 0)
        self.assertEqual(parsed["layout"]["y"], 0)
        self.assertFalse(parsed["layout"]["primary"])
        self.assertNotIn("3840x2160@60.000", parsed["modes"])
        self.assertEqual(parsed["color_mode"], "bt2100")
        self.assertEqual(parsed["rgb_range"], "auto")
        self.assertEqual(
            parsed["display"].connector("HDMI-1").color_mode, "sdr-native"
        )
        self.assertEqual(
            parsed["display"].connector("HDMI-1").rgb_range, "limited"
        )

    def test_battery_apply_no_repeat_and_ac_restore(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = JsonStateStore(Path(temporary) / "runtime.json")
            runner = FakeGdctlRunner()
            controller = RefreshController(runner, store)
            status = controller.reconcile(True, True)
            self.assertTrue(status["active"])
            self.assertEqual(status["prior_mode"], "2880x1800@90.001")
            self.assertEqual(status["target_mode"], "2880x1800@60.001")
            set_commands = [cmd for cmd in runner.commands if cmd[0] == "set"]
            self.assertEqual(len(set_commands), 1)
            self.assertEqual(set_commands[0][-1], "--primary")
            self.assertIn("2880x1800@60.001", set_commands[0])
            self.assertEqual(
                set_commands[0][set_commands[0].index("--color-mode") + 1],
                "bt2100",
            )
            self.assertEqual(
                set_commands[0][set_commands[0].index("--rgb-range") + 1],
                "auto",
            )
            self.assertEqual(
                set_commands[0][set_commands[0].index("--scale") + 1],
                "1.6666666269302368",
            )
            saved = store.load()["refresh"]
            self.assertTrue(saved["active"])
            self.assertEqual(saved["prior_mode"], "2880x1800@90.001")

            before = len(runner.commands)
            controller.reconcile(True, True)
            self.assertEqual(len(runner.commands), before)

            status = controller.reconcile(False, True)
            self.assertFalse(status["active"])
            restore_commands = [cmd for cmd in runner.commands if cmd[0] == "set"][1:]
            self.assertEqual(len(restore_commands), 1)
            self.assertIn("2880x1800@90.001", restore_commands[0])
            self.assertEqual(
                restore_commands[0][restore_commands[0].index("--color-mode") + 1],
                "bt2100",
            )
            self.assertEqual(
                restore_commands[0][restore_commands[0].index("--rgb-range") + 1],
                "auto",
            )
            self.assertEqual(
                restore_commands[0][restore_commands[0].index("--scale") + 1],
                "1.6666666269302368",
            )
            self.assertNotIn("refresh", store.load())

    def test_disabled_does_not_touch_display(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = JsonStateStore(Path(temporary) / "runtime.json")
            runner = FakeGdctlRunner()
            controller = RefreshController(runner, store)
            status = controller.reconcile(True, False)
            self.assertFalse(status["active"])
            self.assertEqual(runner.commands, [])

    def test_desktop_not_ready_retries_and_recovers(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = JsonStateStore(Path(temporary) / "runtime.json")
            runner = FakeGdctlRunner(fail_first=True)
            controller = RefreshController(runner, store)
            status = controller.reconcile(True, True)
            self.assertTrue(status["pending"])
            self.assertFalse(status["active"])
            self.assertEqual(store.load(), {})
            status = controller.reconcile(True, True)
            self.assertFalse(status["pending"])
            self.assertTrue(status["active"])

    def test_restore_saved_state_for_uninstall(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = JsonStateStore(Path(temporary) / "runtime.json")
            runner = FakeGdctlRunner()
            controller = RefreshController(runner, store)
            controller.reconcile(True, True)
            runner.commands.clear()
            self.assertTrue(controller.restore_saved_state())
            set_commands = [cmd for cmd in runner.commands if cmd and cmd[0] == "set"]
            self.assertEqual(len(set_commands), 1)
            self.assertIn("2880x1800@90.001", set_commands[0])
            self.assertNotIn("refresh", store.load())

    def test_restore_saved_state_failure_keeps_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = JsonStateStore(Path(temporary) / "runtime.json")
            runner = FakeGdctlRunner()
            controller = RefreshController(runner, store)
            controller.reconcile(True, True)
            runner.fail_set = True
            runner.commands.clear()
            self.assertFalse(controller.restore_saved_state())
            self.assertIn("refresh", store.load())
            runner.fail_set = False
            self.assertTrue(controller.restore_saved_state())
            self.assertNotIn("refresh", store.load())


class BrightnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.backlight = self.root / "backlight" / "amdgpu_bl1"
        self.backlight.mkdir(parents=True)
        (self.backlight / "max_brightness").write_text("400000\n")
        (self.backlight / "brightness").write_text("400000\n")
        self.store = JsonStateStore(self.root / "runtime.json")

    def tearDown(self):
        self.temp.cleanup()

    def brightness(self):
        return int((self.backlight / "brightness").read_text())

    def test_default_off_never_changes_brightness(self):
        controller = BrightnessController(self.store, self.root / "backlight")
        status = controller.reconcile(True, False, 80)
        self.assertFalse(status["active"])
        self.assertEqual(self.brightness(), 400000)

    def test_cap_restore_and_preserve_user_lower_value(self):
        controller = BrightnessController(self.store, self.root / "backlight")
        status = controller.reconcile(True, True, 80)
        self.assertTrue(status["active"])
        self.assertEqual(self.brightness(), 320000)

        # User lowers brightness below the cap; AC must not clobber it.
        (self.backlight / "brightness").write_text("250000\n")
        controller.reconcile(False, True, 80)
        self.assertEqual(self.brightness(), 250000)
        self.assertNotIn("brightness", self.store.load())

        # New battery cycle records and caps again, then AC restores prior.
        (self.backlight / "brightness").write_text("400000\n")
        controller.reconcile(True, True, 80)
        self.assertEqual(self.brightness(), 320000)
        controller.reconcile(False, True, 80)
        self.assertEqual(self.brightness(), 400000)

    def test_restore_uninstall_from_saved_state(self):
        controller = BrightnessController(self.store, self.root / "backlight")
        controller.reconcile(True, True, 50)
        self.assertEqual(self.brightness(), 200000)
        self.assertTrue(controller.restore_saved_state())
        self.assertEqual(self.brightness(), 400000)

    def test_read_failure_sets_pending_and_retries(self):
        controller = BrightnessController(self.store, self.root / "backlight")
        (self.backlight / "brightness").write_text("not-a-number\n")
        with self.assertLogs("tm2119-power", level="WARNING"):
            status = controller.reconcile(True, True, 80)
        self.assertTrue(status["pending"])
        self.assertIn("amdgpu_bl1", status["error"])
        self.assertEqual(self.store.load(), {})
        (self.backlight / "brightness").write_text("400000\n")
        status = controller.reconcile(True, True, 80)
        self.assertFalse(status["pending"])
        self.assertTrue(status["active"])
        self.assertEqual(self.brightness(), 320000)

    def test_restore_saved_state_partial_failure_keeps_remaining(self):
        second = self.root / "backlight" / "amdgpu_bl2"
        second.mkdir(parents=True)
        (second / "max_brightness").write_text("400000\n")
        (second / "brightness").write_text("400000\n")
        controller = BrightnessController(self.store, self.root / "backlight")
        controller.reconcile(True, True, 50)
        self.assertEqual(self.brightness(), 200000)
        self.assertEqual(int((second / "brightness").read_text()), 200000)
        (self.backlight / "brightness").write_text("corrupt\n")
        with self.assertLogs("tm2119-power", level="WARNING"):
            self.assertFalse(controller.restore_saved_state())
        saved = self.store.load()["brightness"]["devices"]
        self.assertEqual(set(saved), {"amdgpu_bl1"})
        self.assertEqual(int((second / "brightness").read_text()), 400000)


class UsbTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.usb = self.root / "usb"
        self.usb.mkdir()
        self.store = JsonStateStore(self.root / "runtime.json")
        self.add_device("8-1", "05e3", "0610", "auto", bDeviceClass="09")
        self.add_device("8-1.1", "046d", "c52f", "on")
        self.add_device("8-1.4", "343c", "0000", "on")
        self.add_device("9-1", "05e3", "0626", "auto", bDeviceClass="09")
        self.add_device("9-1.3", "05e3", "0749", "on")
        self.add_device("5-1", "1bcf", "2cee", "on")

    def tearDown(self):
        self.temp.cleanup()

    def add_device(self, name, vendor, product, control, bDeviceClass=None):
        path = self.usb / name
        (path / "power").mkdir(parents=True)
        (path / "idVendor").write_text(vendor + "\n")
        (path / "idProduct").write_text(product + "\n")
        (path / "power" / "control").write_text(control + "\n")
        if bDeviceClass:
            (path / "bDeviceClass").write_text(str(bDeviceClass) + "\n")

    def control(self, name):
        return (self.usb / name / "power" / "control").read_text().strip()

    def test_battery_autosuspend_only_whitelisted_devices_then_restore(self):
        controller = UsbAutosuspendController(self.store, self.usb)
        status = controller.reconcile(
            True, True, ("046d:c52f", "05e3:0749"), ()
        )
        self.assertEqual(self.control("8-1.1"), "auto")
        self.assertEqual(self.control("9-1.3"), "auto")
        for untouched in ("8-1", "8-1.4", "9-1", "5-1"):
            self.assertEqual(self.control(untouched), "on" if untouched != "9-1" and untouched != "8-1" else "auto")
        self.assertEqual(self.control("8-1"), "auto")
        self.assertEqual(self.control("9-1"), "auto")
        self.assertEqual(self.control("8-1.4"), "on")
        self.assertEqual(self.control("5-1"), "on")
        saved = self.store.load()["usb"]["devices"]
        self.assertEqual(set(saved), {"8-1.1", "9-1.3"})
        self.assertEqual(saved["8-1.1"]["original"], "on")

        status = controller.reconcile(False, True, ("046d:c52f", "05e3:0749"), ())
        self.assertEqual(self.control("8-1.1"), "on")
        self.assertEqual(self.control("9-1.3"), "on")
        self.assertEqual(self.control("8-1"), "auto")
        self.assertNotIn("usb", self.store.load())

    def test_exclusions_and_hubs_never_suspended_even_if_listed(self):
        controller = UsbAutosuspendController(self.store, self.usb)
        controller.reconcile(
            True,
            True,
            ("046d:c52f", "05e3:0749", "05e3:0610"),
            ("046d:c52f",),
        )
        self.assertEqual(self.control("8-1.1"), "on")
        self.assertEqual(self.control("8-1"), "auto")
        self.assertEqual(self.control("9-1.3"), "auto")
        self.assertNotIn("8-1", self.store.load()["usb"]["devices"])

    def test_restore_uninstall_from_saved_state_matches_by_id(self):
        controller = UsbAutosuspendController(self.store, self.usb)
        controller.reconcile(True, True, ("046d:c52f",), ())
        self.assertEqual(self.control("8-1.1"), "auto")
        self.assertTrue(controller.restore_saved_state())
        self.assertEqual(self.control("8-1.1"), "on")

    def test_replaced_device_records_its_own_original_value(self):
        self.store.save({
            "usb": {
                "devices": {
                    "8-1.1": {
                        "id": "046d:c52f",
                        "original": "auto",
                        "active": True,
                    }
                }
            }
        })
        (self.usb / "8-1.1" / "idVendor").write_text("1234\n")
        (self.usb / "8-1.1" / "idProduct").write_text("5678\n")
        (self.usb / "8-1.1" / "power" / "control").write_text("on\n")
        controller = UsbAutosuspendController(self.store, self.usb)
        controller.reconcile(True, True, ("1234:5678",), ())
        self.assertEqual(self.control("8-1.1"), "auto")
        saved = self.store.load()["usb"]["devices"]["8-1.1"]
        self.assertEqual(saved["id"], "1234:5678")
        self.assertEqual(saved["original"], "on")
        self.assertTrue(saved["active"])

    def test_restore_saved_state_failure_keeps_entry(self):
        controller = UsbAutosuspendController(self.store, self.usb)
        controller.reconcile(True, True, ("046d:c52f",), ())

        def fail_write(path, value):
            raise OSError("read-only")

        controller._write_control = fail_write
        with self.assertLogs("tm2119-power", level="WARNING"):
            self.assertFalse(controller.restore_saved_state())
        self.assertIn("8-1.1", self.store.load()["usb"]["devices"])


class FakeSystemctl:
    def __init__(self, timer_present=True, fail_cat=False, fail_reload=False):
        self.timer_present = timer_present
        self.fail_cat = fail_cat
        self.fail_reload = fail_reload
        self.commands = []

    def run(self, args, timeout=10):
        self.commands.append(list(args))
        if args == ["cat", "xray-failover.timer"]:
            if self.fail_cat:
                return SimpleNamespace(
                    returncode=1,
                    stdout="",
                    stderr="Failed to connect to bus: No such file or directory",
                )
            if self.timer_present:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="No files found for xray-failover.timer.",
            )
        if args == ["daemon-reload"] and self.fail_reload:
            return SimpleNamespace(
                returncode=1, stdout="", stderr="daemon-reload failed"
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")


class XrayTests(unittest.TestCase):
    def test_battery_writes_dropin_and_ac_restores(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            status = controller.reconcile(True, True, 30)
            self.assertTrue(status["active"])
            content = (root / "dropin" / "50-tm2119-battery.conf").read_text()
            self.assertIn("OnUnitActiveSec=\n", content)
            self.assertIn("OnUnitActiveSec=30s", content)
            self.assertIn(["daemon-reload"], runner.commands)
            self.assertIn(["try-restart", "xray-failover.timer"], runner.commands)

            before = len(runner.commands)
            controller.reconcile(True, True, 30)
            self.assertEqual(runner.commands[before:], [["cat", "xray-failover.timer"]])

            controller.reconcile(True, True, 45)
            self.assertIn("OnUnitActiveSec=45s", (root / "dropin" / "50-tm2119-battery.conf").read_text())
            self.assertGreater(len(runner.commands), before)

            status = controller.reconcile(False, True, 45)
            self.assertFalse(status["active"])
            self.assertFalse((root / "dropin" / "50-tm2119-battery.conf").exists())

    def test_absent_timer_is_skipped(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(False)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            status = controller.reconcile(True, True, 30)
            self.assertFalse(status["active"])
            self.assertFalse((root / "dropin" / "50-tm2119-battery.conf").exists())

    def test_dropin_persists_across_service_restart_reconcile(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            controller.reconcile(True, True, 30)
            dropin = root / "dropin" / "50-tm2119-battery.conf"
            self.assertTrue(dropin.exists())
            runner.commands.clear()
            restarted = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            status = restarted.reconcile(True, True, 30)
            self.assertTrue(status["active"])
            self.assertTrue(dropin.exists())
            self.assertIn("OnUnitActiveSec=30s", dropin.read_text())

    def test_restore_saved_state_removes_dropin(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            controller.reconcile(True, True, 30)
            self.assertTrue((root / "dropin" / "50-tm2119-battery.conf").exists())
            self.assertTrue(controller.restore_saved_state())
            self.assertFalse((root / "dropin" / "50-tm2119-battery.conf").exists())

    def test_removed_timer_invalidates_cached_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            self.assertTrue(controller.reconcile(True, True, 30)["active"])
            dropin = root / "dropin" / "50-tm2119-battery.conf"
            self.assertTrue(dropin.exists())
            runner.timer_present = False
            status = controller.reconcile(True, True, 30)
            self.assertFalse(status["active"])
            self.assertFalse(status["pending"])
            self.assertFalse(dropin.exists())
            self.assertFalse(store.load()["xray"]["active"])

    def test_transient_systemctl_failure_keeps_pending_without_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True, fail_cat=True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            with self.assertLogs("tm2119-power", level="WARNING"):
                status = controller.reconcile(True, True, 30)
            self.assertTrue(status["pending"])
            self.assertIsNotNone(status["error"])
            self.assertEqual(store.load(), {})
            self.assertFalse((root / "dropin" / "50-tm2119-battery.conf").exists())
            self.assertEqual(runner.commands, [["cat", "xray-failover.timer"]])
            runner.fail_cat = False
            status = controller.reconcile(True, True, 30)
            self.assertFalse(status["pending"])
            self.assertTrue(status["active"])

    def test_reload_failure_does_not_settle_until_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True, fail_reload=True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            with self.assertLogs("tm2119-power", level="WARNING"):
                status = controller.reconcile(True, True, 30)
            self.assertTrue(status["pending"])
            self.assertTrue(store.load()["xray"].get("reload_pending"))
            runner.fail_reload = False
            status = controller.reconcile(True, True, 30)
            self.assertFalse(status["pending"])
            self.assertTrue(status["active"])
            self.assertNotIn("reload_pending", store.load()["xray"])

    def test_restore_saved_state_failure_preserves_state_for_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = JsonStateStore(root / "runtime.json")
            runner = FakeSystemctl(True)
            controller = XrayTimerController(runner, store, dropin_dir=root / "dropin")
            controller.reconcile(True, True, 30)
            runner.fail_reload = True
            with self.assertLogs("tm2119-power", level="WARNING"):
                self.assertFalse(controller.restore_saved_state())
            self.assertIn("xray", store.load())
            self.assertFalse((root / "dropin" / "50-tm2119-battery.conf").exists())
            runner.fail_reload = False
            self.assertTrue(controller.restore_saved_state())
            self.assertNotIn("xray", store.load())


class FakePPDAction:
    def __init__(self, enabled=False, supported=True, fail=False):
        self.enabled = enabled
        self.supported = supported
        self.fail = fail
        self.calls = []

    def refresh(self):
        return None

    def action_enabled(self, action):
        if action != "amdgpu_dpm" or not self.supported:
            return None
        return self.enabled

    def set_action_enabled(self, action, enabled):
        self.calls.append((action, enabled))
        if self.fail:
            raise RuntimeError("ppd refused")
        self.enabled = enabled


class FakeCommandRunner:
    def __init__(self, fail=False):
        self.commands = []
        self.fail = fail

    def run(self, args, timeout=10):
        self.commands.append(list(args))
        return SimpleNamespace(returncode=1 if self.fail else 0, stdout="", stderr="")


class FlakyConflictStore:
    def __init__(self, inner):
        self.inner = inner
        self.fail_save = True

    def load(self):
        return self.inner.load()

    def save(self, data):
        if self.fail_save:
            raise OSError("disk full")
        self.inner.save(data)


class PpdActionTests(unittest.TestCase):
    def test_enable_and_restore_recorded_prior_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            conflict = JsonStateStore(Path(temporary) / "conflict.json")
            ppd = FakePPDAction(enabled=False)
            controller = PpdActionController(ppd, conflict)
            status = controller.reconcile(True, True)
            self.assertTrue(status["changed"])
            self.assertTrue(ppd.enabled)
            self.assertFalse(status["prior_enabled"])
            self.assertEqual(conflict.load()["amdgpu_dpm"]["enabled"], False)

            status = controller.reconcile(False, True)
            self.assertFalse(ppd.enabled)
            self.assertEqual(status["current_enabled"], False)
            self.assertEqual(status["prior_enabled"], False)

            status = controller.reconcile(True, False)
            self.assertFalse(ppd.enabled)
            status = controller.reconcile(True, True)
            self.assertTrue(ppd.enabled)

    def test_restores_prior_enabled_when_prior_was_true(self):
        with tempfile.TemporaryDirectory() as temporary:
            conflict = JsonStateStore(Path(temporary) / "conflict.json")
            conflict.save({"amdgpu_dpm": {"supported": True, "enabled": True}})
            ppd = FakePPDAction(enabled=True)
            controller = PpdActionController(ppd, conflict)
            status = controller.reconcile(False, True)
            self.assertTrue(ppd.enabled)
            self.assertTrue(status["current_enabled"])
            controller.reconcile(True, True)
            self.assertTrue(ppd.enabled)

    def test_disabling_previously_enabled_action_restores_forced_low_gpu_dpm(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            conflict = JsonStateStore(root / "conflict.json")
            conflict.save({"amdgpu_dpm": {"supported": True, "enabled": False}})
            dpm = root / "power_dpm_force_performance_level"
            dpm.write_text("low\n")
            ppd = FakePPDAction(enabled=True)
            controller = PpdActionController(ppd, conflict, dpm_paths=(dpm,))
            status = controller.reconcile(True, False)
            self.assertFalse(ppd.enabled)
            self.assertTrue(status["changed"])
            self.assertEqual(dpm.read_text().strip(), "auto")

    def test_falls_back_to_powerprofilesctl(self):
        with tempfile.TemporaryDirectory() as temporary:
            conflict = JsonStateStore(Path(temporary) / "conflict.json")
            ppd = FakePPDAction(enabled=False, fail=True)
            runner = FakeCommandRunner()
            controller = PpdActionController(ppd, conflict, runner=runner)
            status = controller.reconcile(True, True)
            self.assertTrue(status["changed"])
            self.assertEqual(runner.commands, [["configure-action", "amdgpu_dpm", "--enable"]])

    def test_unsupported_action_is_skipped(self):
        with tempfile.TemporaryDirectory() as temporary:
            conflict = JsonStateStore(Path(temporary) / "conflict.json")
            ppd = FakePPDAction(supported=False)
            controller = PpdActionController(ppd, conflict)
            status = controller.reconcile(True, True)
            self.assertFalse(status["supported"])
            self.assertEqual(ppd.calls, [])

    def test_prior_state_save_failure_blocks_mutation_until_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            inner = JsonStateStore(Path(temporary) / "conflict.json")
            conflict = FlakyConflictStore(inner)
            ppd = FakePPDAction(enabled=False)
            controller = PpdActionController(ppd, conflict)
            with self.assertLogs("tm2119-power", level="WARNING"):
                status = controller.reconcile(True, True)
            self.assertTrue(status["pending"])
            self.assertIn("prior state", status["error"])
            self.assertFalse(status["changed"])
            self.assertEqual(ppd.calls, [])
            self.assertFalse(ppd.enabled)
            self.assertEqual(inner.load(), {})
            conflict.fail_save = False
            status = controller.reconcile(True, True)
            self.assertFalse(status["pending"])
            self.assertTrue(status["changed"])
            self.assertEqual(ppd.calls, [("amdgpu_dpm", True)])
            self.assertEqual(inner.load()["amdgpu_dpm"]["enabled"], False)


class FakeSideEffect:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def reconcile(self, *args):
        self.calls.append(args)
        if self.fail:
            raise RuntimeError("boom")
        return {}

    def status(self):
        return {"called": True}


class CoordinatorTests(unittest.TestCase):
    def test_failure_isolation_and_restore_calls(self):
        refresh = FakeSideEffect(fail=True)
        brightness = FakeSideEffect()
        usb = FakeSideEffect()
        xray = FakeSideEffect()
        action = FakeSideEffect()
        coordinator = SideEffectCoordinator(
            refresh=refresh,
            brightness=brightness,
            usb=usb,
            xray=xray,
            ppd_action=action,
        )
        config = PolicyConfig()
        with self.assertLogs("tm2119-power", level="WARNING"):
            status = coordinator.reconcile(True, config)
        self.assertTrue(status["refresh"]["called"])
        self.assertTrue(brightness.calls)
        self.assertTrue(usb.calls)
        self.assertTrue(xray.calls)
        self.assertTrue(action.calls)
        brightness.calls.clear()
        coordinator.restore_all()
        self.assertTrue(brightness.calls)


if __name__ == "__main__":
    unittest.main()
