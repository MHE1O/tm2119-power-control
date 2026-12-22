import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import PolicyConfig
from tm2119_power.display_layout import (
    ConnectorInfo,
    DesktopUnavailable,
    DisplayLayout,
    LogicalMonitorInfo,
    build_gdctl_layout_args,
    combine_display_layouts,
    parse_display_layout,
)
from tm2119_power.display_scaling import (
    FullscreenScalingController,
    is_applied_scale,
    is_fractional_scale,
)
from tm2119_power.side_effects import (
    RefreshController,
    SideEffectCoordinator,
)
from tm2119_power.state import JsonStateStore


SINGLE_LAYOUT = DisplayLayout(
    connectors=(
        ConnectorInfo(
            name="eDP-1",
            builtin=True,
            display_name="Built-in display",
            current_mode="2880x1800@90.001",
            modes=("2880x1800@90.001", "2880x1800@60.001"),
            color_mode="bt2100",
            rgb_range="auto",
        ),
    ),
    logical_monitors=(
        LogicalMonitorInfo(
            index=1, x=0, y=0, scale="1.6666666269302368",
            transform="normal", primary=True, connectors=("eDP-1",),
        ),
    ),
)

MULTI_LAYOUT = DisplayLayout(
    connectors=(
        ConnectorInfo(
            name="HDMI-1", builtin=False,
            display_name="Dell Inc. DELL U2720Q",
            current_mode="3840x2160@60.000",
            modes=("3840x2160@60.000", "2560x1440@60.000"),
            color_mode="sdr-native",
            rgb_range="limited",
        ),
        ConnectorInfo(
            name="eDP-1", builtin=True, display_name="Built-in display",
            current_mode="2880x1800@90.001",
            modes=("2880x1800@90.001", "2880x1800@60.001"),
            color_mode="bt2100",
            rgb_range="auto",
        ),
    ),
    logical_monitors=(
        LogicalMonitorInfo(
            index=1, x=2880, y=0, scale="1.0", transform="normal",
            primary=True, connectors=("HDMI-1",),
        ),
        LogicalMonitorInfo(
            index=2, x=0, y=0, scale="1.6666666269302368",
            transform="90", primary=False, connectors=("eDP-1",),
        ),
    ),
)


def render_layout(
    layout: DisplayLayout,
    *,
    include_modes: bool = True,
    include_properties: bool = True,
) -> str:
    lines = ["Monitors:"]
    for connector in layout.connectors:
        suffix = f" ({connector.display_name})" if connector.display_name else ""
        lines.append(f"Monitor {connector.name}{suffix}")
        lines.append("Current mode")
        lines.append(connector.current_mode or "")
        if include_modes:
            lines.append(f"Modes ({len(connector.modes)})")
            lines.extend(connector.modes)
        if include_properties:
            properties = []
            if connector.color_mode is not None:
                properties.append(("color-mode", connector.color_mode))
            if connector.rgb_range is not None:
                properties.append(("rgb-range", connector.rgb_range))
            if properties:
                lines.append(f"Properties: ({len(properties)})")
                for key, value in properties:
                    lines.append(f"{key} ⇒  {value}")
    lines.append("")
    lines.append("Logical monitors:")
    for logical in layout.logical_monitors:
        lines.append(f"Logical monitor #{logical.index}")
        lines.append(f"Position: ({logical.x}, {logical.y})")
        lines.append(f"Scale: {logical.scale}")
        lines.append(f"Transform: {logical.transform}")
        lines.append(f"Primary: {'yes' if logical.primary else 'no'}")
        lines.append(f"Monitors: ({len(logical.connectors)})")
        for name in logical.connectors:
            connector = layout.connector(name)
            suffix = (
                f" ({connector.display_name})"
                if connector is not None and connector.display_name else ""
            )
            lines.append(f"{name}{suffix}")
    return "\n".join(lines) + "\n"


class StatefulGdctl:
    def __init__(self, layout: DisplayLayout):
        self.connectors = {c.name: c for c in layout.connectors}
        self.logicals = [
            {"index": l.index, "x": l.x, "y": l.y, "scale": l.scale,
             "transform": l.transform, "primary": l.primary,
             "connectors": list(l.connectors)}
            for l in layout.logical_monitors
        ]
        self.commands = []
        self.fail_set = False
        self.fail_show = False

    def layout(self) -> DisplayLayout:
        return DisplayLayout(
            connectors=tuple(self.connectors[name] for name in self.connectors),
            logical_monitors=tuple(
                LogicalMonitorInfo(
                    index=logical["index"], x=logical["x"], y=logical["y"],
                    scale=logical["scale"], transform=logical["transform"],
                    primary=logical["primary"],
                    connectors=tuple(logical["connectors"]),
                )
                for logical in self.logicals
            ),
        )

    def run(self, args, timeout=10):
        self.commands.append(list(args))
        if args and args[0] == "show":
            if self.fail_show:
                raise DesktopUnavailable("show failed")
            modes = "--modes" in args
            properties = "-p" in args
            return SimpleNamespace(
                returncode=0,
                stdout=render_layout(
                    self.layout(),
                    include_modes=modes,
                    include_properties=properties,
                ),
                stderr="",
            )
        if args and args[0] == "set":
            if self.fail_set:
                raise DesktopUnavailable("set failed")
            self._apply(args)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected")

    def _apply(self, args):
        self.logicals = []
        logical = None
        connector = None
        index = 0
        while index < len(args):
            token = args[index]
            if token == "--logical-monitor":
                logical = {"index": len(self.logicals) + 1, "x": 0, "y": 0,
                           "scale": None, "transform": "normal",
                           "primary": False, "connectors": []}
                self.logicals.append(logical)
            elif token == "--monitor":
                index += 1
                connector = args[index]
                logical["connectors"].append(connector)
                # Real gdctl resets unspecified per-monitor properties to
                # defaults; the builder must emit them to preserve HDR.
                self.connectors[connector] = replace(
                    self.connectors[connector],
                    color_mode="default",
                    rgb_range="auto",
                )
            elif token == "--mode":
                index += 1
                self.connectors[connector] = replace(
                    self.connectors[connector], current_mode=args[index]
                )
            elif token == "--color-mode":
                index += 1
                self.connectors[connector] = replace(
                    self.connectors[connector], color_mode=args[index]
                )
            elif token == "--rgb-range":
                index += 1
                self.connectors[connector] = replace(
                    self.connectors[connector], rgb_range=args[index]
                )
            elif token == "--scale":
                index += 1
                logical["scale"] = args[index]
            elif token == "--transform":
                index += 1
                logical["transform"] = args[index]
            elif token == "--x":
                index += 1
                logical["x"] = int(args[index])
            elif token == "--y":
                index += 1
                logical["y"] = int(args[index])
            elif token == "--primary":
                logical["primary"] = True
            index += 1

    def sets(self):
        return [command for command in self.commands if command and command[0] == "set"]

    def current_mode(self, connector="eDP-1"):
        return self.connectors[connector].current_mode

    def current_color_mode(self, connector="eDP-1"):
        return self.connectors[connector].color_mode

    def current_rgb_range(self, connector="eDP-1"):
        return self.connectors[connector].rgb_range

    def current_scale(self, connector="eDP-1"):
        for logical in self.logicals:
            if connector in logical["connectors"]:
                return logical["scale"]
        return None


class LayoutHelperTests(unittest.TestCase):
    def test_multi_monitor_layout_parse_and_complete_emit(self):
        layout = parse_display_layout(render_layout(MULTI_LAYOUT))
        self.assertEqual([c.name for c in layout.connectors], ["HDMI-1", "eDP-1"])
        parsed_connectors = {c.name: c for c in layout.connectors}
        self.assertEqual(parsed_connectors["HDMI-1"].color_mode, "sdr-native")
        self.assertEqual(parsed_connectors["HDMI-1"].rgb_range, "limited")
        self.assertEqual(parsed_connectors["eDP-1"].color_mode, "bt2100")
        self.assertEqual(parsed_connectors["eDP-1"].rgb_range, "auto")
        self.assertEqual(len(layout.logical_monitors), 2)
        self.assertEqual(layout.builtin_connector.name, "eDP-1")
        self.assertFalse(layout.is_single_builtin)
        args = build_gdctl_layout_args(layout, {"eDP-1": {"scale": "1"}})
        self.assertEqual(args.count("--logical-monitor"), 2)
        self.assertIn("HDMI-1", args)
        self.assertIn("eDP-1", args)
        self.assertIn("3840x2160@60.000", args)
        self.assertIn("2880x1800@90.001", args)
        self.assertNotIn("--persistent", args)
        # HDMI-1 keeps its own scale/transform/position/primary unchanged.
        hdmi_index = args.index("HDMI-1")
        self.assertIn("1.0", args[hdmi_index:args.index("--logical-monitor", hdmi_index)])
        edp_start = args.index("eDP-1")
        self.assertIn("1", args[edp_start:])
        self.assertIn("90", args[edp_start:])
        self.assertEqual(
            args[hdmi_index + 1:hdmi_index + 7],
            ["--mode", "3840x2160@60.000", "--color-mode", "sdr-native",
             "--rgb-range", "limited"],
        )
        self.assertEqual(
            args[edp_start + 1:edp_start + 7],
            ["--mode", "2880x1800@90.001", "--color-mode", "bt2100",
             "--rgb-range", "auto"],
        )

    def test_parser_reads_monitor_properties_and_combine_keeps_them(self):
        show_text = """Monitors:
└──Monitor eDP-1 (Built-in display)
   ├──Current mode
   │   └──2880x1800@90.001
   │       └──Properties: (2)
   │           ├──is-current ⇒  yes
   │           └──is-preferred ⇒  yes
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
        show_layout = parse_display_layout(show_text)
        connector = show_layout.connector("eDP-1")
        self.assertEqual(connector.color_mode, "bt2100")
        self.assertEqual(connector.rgb_range, "auto")
        self.assertEqual(connector.current_mode, "2880x1800@90.001")
        modes_layout = parse_display_layout(render_layout(
            SINGLE_LAYOUT, include_modes=True, include_properties=False
        ))
        combined = combine_display_layouts(show_layout, modes_layout)
        combined_connector = combined.connector("eDP-1")
        self.assertEqual(combined_connector.color_mode, "bt2100")
        self.assertEqual(combined_connector.rgb_range, "auto")
        self.assertIn("2880x1800@60.001", combined_connector.modes)

    def test_parser_accepts_ascii_arrows_and_missing_properties(self):
        ascii_props = """Monitors:
Monitor eDP-1 (Built-in display)
Current mode
2880x1800@90.001
Properties: (2)
color-mode => bt2100
rgb-range -> auto
Logical monitors:
Logical monitor #1
Position: (0, 0)
Scale: 1.6666666269302368
Transform: normal
Primary: yes
Monitors: (1)
eDP-1 (Built-in display)
"""
        layout = parse_display_layout(ascii_props)
        connector = layout.connector("eDP-1")
        self.assertEqual(connector.color_mode, "bt2100")
        self.assertEqual(connector.rgb_range, "auto")
        plain = parse_display_layout(render_layout(
            SINGLE_LAYOUT, include_modes=False, include_properties=False
        ))
        plain_connector = plain.connector("eDP-1")
        self.assertIsNone(plain_connector.color_mode)
        self.assertIsNone(plain_connector.rgb_range)
        args = build_gdctl_layout_args(plain, {"eDP-1": {"scale": "1"}})
        self.assertNotIn("--color-mode", args)
        self.assertNotIn("--rgb-range", args)

    def test_single_builtin_gate(self):
        self.assertTrue(SINGLE_LAYOUT.is_single_builtin)
        mirrored = DisplayLayout(
            connectors=SINGLE_LAYOUT.connectors + (ConnectorInfo(
                name="HDMI-1", display_name="Dell", current_mode="3840x2160@60.000",
            ),),
            logical_monitors=(
                LogicalMonitorInfo(
                    index=1, x=0, y=0, scale="1.6666666269302368",
                    transform="normal", primary=True,
                    connectors=("eDP-1", "HDMI-1"),
                ),
            ),
        )
        self.assertFalse(mirrored.is_single_builtin)

    def test_updating_unknown_connector_is_rejected(self):
        from tm2119_power.display_layout import SideEffectError
        with self.assertRaises(SideEffectError):
            build_gdctl_layout_args(SINGLE_LAYOUT, {"HDMI-9": {"scale": "1"}})


class RefreshMultiMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = JsonStateStore(Path(self.temp.name) / "runtime.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_refresh_preserves_external_monitor_and_non_primary_builtin(self):
        runner = StatefulGdctl(MULTI_LAYOUT)
        controller = RefreshController(runner, self.store)
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        sets = runner.sets()
        self.assertEqual(len(sets), 1)
        command = sets[0]
        self.assertEqual(command.count("--logical-monitor"), 2)
        hdmi = command.index("HDMI-1")
        edp = command.index("eDP-1")
        self.assertIn("3840x2160@60.000", command[hdmi:edp])
        self.assertIn("2880x1800@60.001", command[edp:])
        self.assertIn("90", command[edp:])
        self.assertEqual(command[command.index("--color-mode") + 1], "sdr-native")
        self.assertIn("bt2100", command[edp:])
        self.assertIn("auto", command[edp:])
        self.assertEqual(runner.current_mode("HDMI-1"), "3840x2160@60.000")
        self.assertEqual(runner.current_mode("eDP-1"), "2880x1800@60.001")
        self.assertEqual(runner.current_color_mode("HDMI-1"), "sdr-native")
        self.assertEqual(runner.current_rgb_range("HDMI-1"), "limited")
        self.assertEqual(runner.current_color_mode("eDP-1"), "bt2100")
        self.assertEqual(runner.current_rgb_range("eDP-1"), "auto")
        saved = self.store.load()["refresh"]
        self.assertNotIn("layout", saved)
        self.assertEqual(saved["prior_mode"], "2880x1800@90.001")
        # Restore on AC reads the current layout and re-emits both monitors.
        runner.commands.clear()
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        sets = runner.sets()
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0].count("--logical-monitor"), 2)
        self.assertIn("HDMI-1", sets[0])
        self.assertIn("eDP-1", sets[0])
        self.assertIn("2880x1800@90.001", sets[0])
        self.assertIn("--color-mode", sets[0])
        self.assertIn("--rgb-range", sets[0])
        self.assertIn("bt2100", sets[0])
        self.assertEqual(runner.current_mode("eDP-1"), "2880x1800@90.001")
        self.assertEqual(runner.current_mode("HDMI-1"), "3840x2160@60.000")
        self.assertEqual(runner.current_color_mode("HDMI-1"), "sdr-native")
        self.assertEqual(runner.current_rgb_range("HDMI-1"), "limited")
        self.assertEqual(runner.current_color_mode("eDP-1"), "bt2100")
        self.assertEqual(runner.current_rgb_range("eDP-1"), "auto")


class FailingStore:
    """Runtime store wrapper that can fail all writes on demand."""

    def __init__(self, inner):
        self.inner = inner
        self.fail_writes = False
        self.writes = 0

    def load(self):
        return self.inner.load()

    def update(self, **values):
        self.writes += 1
        if self.fail_writes:
            raise OSError("simulated runtime state write failure")
        return self.inner.update(**values)

    def remove(self, key):
        self.writes += 1
        if self.fail_writes:
            raise OSError("simulated runtime state write failure")
        return self.inner.remove(key)


class FullscreenScalingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = JsonStateStore(Path(self.temp.name) / "runtime.json")

    def tearDown(self):
        self.temp.cleanup()

    def controller(self, layout=SINGLE_LAYOUT):
        runner = StatefulGdctl(layout)
        return runner, FullscreenScalingController(runner, self.store)

    def test_scale_helpers(self):
        self.assertTrue(is_applied_scale("1"))
        self.assertTrue(is_applied_scale("1.0"))
        self.assertFalse(is_applied_scale("1.25"))
        self.assertTrue(is_fractional_scale("1.6666666269302368"))
        self.assertTrue(is_fractional_scale("1.25"))
        self.assertFalse(is_fractional_scale("2.0"))
        self.assertFalse(is_fractional_scale("1"))

    def test_disabled_or_windowed_leaves_display_unchanged(self):
        runner, controller = self.controller()
        status = controller.reconcile(True, False)
        self.assertFalse(status["active"])
        self.assertEqual(runner.sets(), [])
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(self.store.load(), {})

    def test_apply_scale_one_non_persistently_preserving_layout(self):
        for on_battery in (False, True):
            with self.subTest(on_battery=on_battery):
                if self.store.path.exists():
                    self.store.delete()
                runner, controller = self.controller()
                status = controller.reconcile(True, True)
                self.assertTrue(status["active"])
                self.assertEqual(status["state"], "applied")
                self.assertEqual(status["prior_scale"], "1.6666666269302368")
                self.assertEqual(runner.sets(), [[
                    "set", "--logical-monitor", "--monitor", "eDP-1",
                    "--mode", "2880x1800@90.001", "--color-mode", "bt2100",
                    "--rgb-range", "auto", "--scale", "1",
                    "--transform", "normal", "--x", "0", "--y", "0",
                    "--primary",
                ]])
                self.assertNotIn("--persistent", runner.sets()[0])
                self.assertEqual(runner.current_scale(), "1")
                self.assertEqual(runner.current_color_mode(), "bt2100")
                self.assertEqual(runner.current_rgb_range(), "auto")
                saved = self.store.load()["fullscreen_scaling"]
                self.assertTrue(saved["active"])
                self.assertEqual(saved["connector"], "eDP-1")
                self.assertEqual(saved["prior_scale"], "1.6666666269302368")
                # Latch: a repeated reconcile while fullscreen holds does not set again.
                before = len(runner.sets())
                status = controller.reconcile(True, True)
                self.assertTrue(status["active"])
                self.assertEqual(status["state"], "applied")
                self.assertEqual(len(runner.sets()), before)

    def test_hdr_color_mode_and_rgb_range_preserved_on_scaling_apply_and_restore(self):
        runner, controller = self.controller()
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        apply_command = runner.sets()[0]
        mode_index = apply_command.index("--mode")
        self.assertEqual(
            apply_command[mode_index:mode_index + 6],
            ["--mode", "2880x1800@90.001", "--color-mode", "bt2100",
             "--rgb-range", "auto"],
        )
        self.assertEqual(runner.current_scale(), "1")
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")
        runner.commands.clear()
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "inactive")
        restore_command = runner.sets()[0]
        mode_index = restore_command.index("--mode")
        self.assertEqual(
            restore_command[mode_index:mode_index + 6],
            ["--mode", "2880x1800@90.001", "--color-mode", "bt2100",
             "--rgb-range", "auto"],
        )
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")

    def test_user_hdr_change_during_session_is_respected_on_restore(self):
        runner, controller = self.controller()
        controller.reconcile(True, True)
        self.assertEqual(runner.current_color_mode(), "bt2100")
        # The user changes HDR/RGB range while scale 1 remains applied; the
        # restore write must re-read and keep the current properties.
        runner.connectors["eDP-1"] = replace(
            runner.connectors["eDP-1"],
            color_mode="sdr-native",
            rgb_range="full",
        )
        runner.commands.clear()
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "inactive")
        self.assertFalse(status["overridden"])
        restore_command = runner.sets()[0]
        self.assertEqual(
            restore_command[restore_command.index("--color-mode") + 1],
            "sdr-native",
        )
        self.assertEqual(
            restore_command[restore_command.index("--rgb-range") + 1],
            "full",
        )
        self.assertEqual(runner.current_color_mode(), "sdr-native")
        self.assertEqual(runner.current_rgb_range(), "full")
        self.assertEqual(runner.current_scale(), "1.6666666269302368")

    def test_integer_scale_is_left_unchanged(self):
        for scale in ("1.0", "2.0"):
            with self.subTest(scale=scale):
                if self.store.path.exists():
                    self.store.delete()
                layout = replace(
                    SINGLE_LAYOUT,
                    logical_monitors=(replace(
                        SINGLE_LAYOUT.logical_monitors[0], scale=scale
                    ),),
                )
                runner, controller = self.controller(layout)
                status = controller.reconcile(True, True)
                self.assertFalse(status["active"])
                self.assertEqual(runner.sets(), [])
                self.assertEqual(runner.current_scale(), scale)
                self.assertEqual(self.store.load(), {})

    def test_multi_monitor_skips_scaling(self):
        runner, controller = self.controller(MULTI_LAYOUT)
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(self.store.load(), {})

    def test_mid_game_switch_and_startup_adopt_existing_scale(self):
        runner, controller = self.controller()
        self.assertFalse(controller.reconcile(True, False)["active"])
        self.assertEqual(runner.sets(), [])
        # Switch becomes enabled mid-game: apply now.
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        self.assertEqual(len(runner.sets()), 1)
        # Simulated fresh daemon startup with a fullscreen game still running.
        fresh_runner, fresh_controller = self.controller(runner.layout())
        status = fresh_controller.reconcile(True, True)
        self.assertTrue(status["active"])
        self.assertEqual(status["state"], "applied")
        self.assertEqual(fresh_runner.sets(), [])
        self.assertEqual(self.store.load()["fullscreen_scaling"]["prior_scale"],
                         "1.6666666269302368")

    def test_focus_loss_and_switch_off_restore_prior_scale(self):
        runner, controller = self.controller()
        controller.reconcile(True, True)
        runner.commands.clear()
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "inactive")
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        sets = runner.sets()
        self.assertEqual(len(sets), 1)
        self.assertIn("1.6666666269302368", sets[0])
        self.assertIn("2880x1800@90.001", sets[0])
        self.assertNotIn("fullscreen_scaling", self.store.load())
        # Switch off while fullscreen also restores.
        controller.reconcile(True, True)
        runner.commands.clear()
        status = controller.reconcile(True, False)
        self.assertFalse(status["active"])
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(len(runner.sets()), 1)
        self.assertNotIn("fullscreen_scaling", self.store.load())

    def test_startup_reconciles_stale_state(self):
        # Stale active state + current scale still 1: restore prior scale.
        runner, controller = self.controller()
        self.store.save({"fullscreen_scaling": {
            "active": True, "connector": "eDP-1",
            "prior_scale": "1.6666666269302368", "applied_scale": "1",
        }})
        layout_at_one = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="1.0"
            ),),
        )
        runner = StatefulGdctl(layout_at_one)
        controller = FullscreenScalingController(runner, self.store)
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(len(runner.sets()), 1)
        self.assertNotIn("fullscreen_scaling", self.store.load())
        # Stale active state + scale changed manually: clear without writing.
        self.store.save({"fullscreen_scaling": {
            "active": True, "connector": "eDP-1",
            "prior_scale": "1.6666666269302368", "applied_scale": "1",
        }})
        manual = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="1.25"
            ),),
        )
        runner2, controller2 = self.controller(manual)
        status = controller2.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(runner2.sets(), [])
        self.assertEqual(runner2.current_scale(), "1.25")
        self.assertNotIn("fullscreen_scaling", self.store.load())

    def test_manual_scale_override_is_not_overwritten(self):
        runner, controller = self.controller()
        controller.reconcile(True, True)
        # User changes scale manually while the fullscreen game is active.
        runner.logicals[0]["scale"] = "1.25"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["overridden"])
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.25")
        saved = self.store.load()["fullscreen_scaling"]
        self.assertTrue(saved["overridden"])
        self.assertFalse(saved["active"])
        # Still latched overridden for this fullscreen session.
        status = controller.reconcile(True, True)
        self.assertEqual(status["state"], "overridden")
        self.assertEqual(runner.sets(), [])
        # Losing fullscreen clears the override; a new session may apply again.
        status = controller.reconcile(False, True)
        self.assertEqual(status["state"], "inactive")
        self.assertNotIn("fullscreen_scaling", self.store.load())
        self.assertEqual(runner.current_scale(), "1.25")
        runner.logicals[0]["scale"] = "1.6666666269302368"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        self.assertEqual(len(runner.sets()), 1)

    def test_manual_override_latch_survives_state_store_failure(self):
        runner = StatefulGdctl(SINGLE_LAYOUT)
        failing = FailingStore(self.store)
        controller = FullscreenScalingController(runner, failing)
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        self.assertEqual(runner.current_scale(), "1")
        # The user changes scale manually while fullscreen stays active; the
        # runtime store fails when the overridden record is persisted.
        runner.logicals[0]["scale"] = "1.25"
        failing.fail_writes = True
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["overridden"])
        self.assertTrue(status["pending"])
        self.assertIn("override state", status["error"])
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.25")
        # While latched, a repeated reconcile does not apply scale 1 or touch
        # display helpers; it retries persistence and keeps the error pending.
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["overridden"])
        self.assertTrue(status["pending"])
        self.assertIn("override state", status["error"])
        self.assertEqual(runner.commands, [])
        self.assertEqual(runner.current_scale(), "1.25")
        # Losing fullscreen clears the in-memory latch even while store clears
        # still fail, and reports the pending cleanup error.
        status = controller.reconcile(False, True)
        self.assertEqual(status["state"], "inactive")
        self.assertFalse(status["overridden"])
        self.assertTrue(status["pending"])
        self.assertIn("clear fullscreen scaling state", status["error"])
        self.assertEqual(runner.commands, [])
        self.assertEqual(runner.current_scale(), "1.25")
        # Once the store recovers, the stale record is cleared and a later
        # fullscreen session applies scale 1 normally.
        failing.fail_writes = False
        runner.logicals[0]["scale"] = "1.6666666269302368"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertFalse(status["pending"])
        self.assertIsNone(status["error"])
        self.assertEqual(status["state"], "applied")
        self.assertTrue(status["active"])
        self.assertEqual(runner.current_scale(), "1")
        self.assertEqual(len(runner.sets()), 1)
        saved = self.store.load()["fullscreen_scaling"]
        self.assertTrue(saved["active"])
        self.assertNotIn("overridden", saved)

    def test_manual_override_latch_persists_after_store_recovers(self):
        runner = StatefulGdctl(SINGLE_LAYOUT)
        failing = FailingStore(self.store)
        controller = FullscreenScalingController(runner, failing)
        controller.reconcile(True, True)
        runner.logicals[0]["scale"] = "1.25"
        failing.fail_writes = True
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["pending"])
        # Store recovers while fullscreen still holds: retry persists the
        # overridden record and clears the pending error without a display write.
        failing.fail_writes = False
        status = controller.reconcile(True, True)
        self.assertFalse(status["pending"])
        self.assertIsNone(status["error"])
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["overridden"])
        saved = self.store.load()["fullscreen_scaling"]
        self.assertTrue(saved["overridden"])
        self.assertFalse(saved["active"])
        self.assertEqual(saved["connector"], "eDP-1")
        self.assertEqual(saved["prior_scale"], "1.6666666269302368")
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.25")
        # Losing fullscreen clears the persisted override latch.
        status = controller.reconcile(False, True)
        self.assertEqual(status["state"], "inactive")
        self.assertFalse(status["overridden"])
        self.assertNotIn("fullscreen_scaling", self.store.load())

    def test_manual_change_while_integer_initial_scale_is_latched(self):
        layout_at_two = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="2.0"
            ),),
        )
        runner, controller = self.controller(layout_at_two)
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "inactive")
        self.assertEqual(runner.sets(), [])
        self.assertEqual(self.store.load(), {})
        # The user changes the built-in scale while the fullscreen game stays
        # active; scaling was inactive because the session began at 2.0.
        runner.logicals[0]["scale"] = "1.5"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["overridden"])
        self.assertEqual(status["current_scale"], "1.5")
        self.assertEqual(status["prior_scale"], "2.0")
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.5")
        saved = self.store.load()["fullscreen_scaling"]
        self.assertTrue(saved["overridden"])
        self.assertFalse(saved["active"])
        self.assertEqual(saved["connector"], "eDP-1")
        self.assertEqual(saved["prior_scale"], "2.0")
        # Still latched overridden for this fullscreen session.
        status = controller.reconcile(True, True)
        self.assertEqual(status["state"], "overridden")
        self.assertEqual(runner.sets(), [])
        # Losing fullscreen resets the baseline and clears the latch; a later
        # fullscreen session applies scale 1 normally.
        status = controller.reconcile(False, True)
        self.assertEqual(status["state"], "inactive")
        self.assertNotIn("fullscreen_scaling", self.store.load())
        self.assertEqual(runner.current_scale(), "1.5")
        runner.logicals[0]["scale"] = "1.6666666269302368"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        self.assertEqual(status["state"], "applied")
        self.assertEqual(len(runner.sets()), 1)
        self.assertEqual(runner.current_scale(), "1")

    def test_manual_change_while_multi_monitor_is_latched(self):
        runner, controller = self.controller(MULTI_LAYOUT)
        status = controller.reconcile(True, True)
        self.assertFalse(status["active"])
        self.assertEqual(runner.sets(), [])
        self.assertEqual(self.store.load(), {})
        # The user changes the built-in scale while the multi-monitor layout is
        # active (scaling skipped); the session baseline records the change.
        for logical in runner.logicals:
            if "eDP-1" in logical["connectors"]:
                logical["scale"] = "1.25"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertEqual(status["state"], "overridden")
        self.assertTrue(status["overridden"])
        self.assertEqual(status["prior_scale"], "1.6666666269302368")
        self.assertEqual(status["current_scale"], "1.25")
        self.assertEqual(runner.sets(), [])
        saved = self.store.load()["fullscreen_scaling"]
        self.assertTrue(saved["overridden"])
        self.assertFalse(saved["active"])
        self.assertEqual(saved["connector"], "eDP-1")
        self.assertEqual(saved["prior_scale"], "1.6666666269302368")
        # Unplugging the external monitor yields a single-built-in layout with
        # the manual scale; the latched override prevents applying scale 1.
        manual_single = replace(
            SINGLE_LAYOUT,
            logical_monitors=(replace(
                SINGLE_LAYOUT.logical_monitors[0], scale="1.25"
            ),),
        )
        runner.connectors = {
            connector.name: connector for connector in manual_single.connectors
        }
        runner.logicals = [
            {
                "index": logical.index,
                "x": logical.x,
                "y": logical.y,
                "scale": logical.scale,
                "transform": logical.transform,
                "primary": logical.primary,
                "connectors": list(logical.connectors),
            }
            for logical in manual_single.logical_monitors
        ]
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertEqual(status["state"], "overridden")
        self.assertFalse(status["active"])
        self.assertEqual(runner.current_scale(), "1.25")
        self.assertEqual(runner.sets(), [])
        # Disabling the switch clears the latch/baseline so a later enabled
        # session applies scale 1 normally.
        status = controller.reconcile(True, False)
        self.assertEqual(status["state"], "inactive")
        self.assertNotIn("fullscreen_scaling", self.store.load())
        runner.logicals[0]["scale"] = "1.6666666269302368"
        runner.commands.clear()
        status = controller.reconcile(True, True)
        self.assertTrue(status["active"])
        self.assertEqual(status["state"], "applied")
        self.assertEqual(runner.current_scale(), "1")
        self.assertEqual(len(runner.sets()), 1)

    def test_restore_saved_state_cleanup_recovery_resets_pending_status(self):
        runner = StatefulGdctl(SINGLE_LAYOUT)
        failing = FailingStore(self.store)
        controller = FullscreenScalingController(runner, failing)
        self.assertTrue(controller.reconcile(True, True)["active"])
        runner.commands.clear()
        # User changes scale, fullscreen is lost, and the stale applied record
        # cannot be cleared because the runtime store fails writes.
        runner.logicals[0]["scale"] = "1.25"
        failing.fail_writes = True
        status = controller.reconcile(False, True)
        self.assertEqual(status["state"], "inactive")
        self.assertTrue(status["pending"])
        self.assertIn("clear fullscreen scaling state", status["error"])
        self.assertIn("fullscreen_scaling", self.store.load())
        # Still failing: restore reports failure and keeps pending/error state.
        self.assertFalse(controller.restore_saved_state())
        status = controller.status()
        self.assertTrue(status["pending"])
        self.assertIn("clear fullscreen scaling state", status["error"])
        self.assertIn("fullscreen_scaling", self.store.load())
        # Store recovers: delayed cleanup succeeds and resets stale status.
        failing.fail_writes = False
        self.assertTrue(controller.restore_saved_state())
        status = controller.status()
        self.assertFalse(status["pending"])
        self.assertIsNone(status["error"])
        self.assertEqual(status["state"], "inactive")
        self.assertFalse(status["active"])
        self.assertFalse(status["overridden"])
        self.assertIsNone(status["connector"])
        self.assertIsNone(status["prior_scale"])
        self.assertIsNone(status["current_scale"])
        self.assertNotIn("fullscreen_scaling", self.store.load())
        self.assertEqual(runner.current_scale(), "1.25")
        self.assertEqual(runner.sets(), [])

    def test_manual_change_before_exit_is_not_overwritten(self):
        runner, controller = self.controller()
        controller.reconcile(True, True)
        runner.logicals[0]["scale"] = "1.25"
        runner.commands.clear()
        status = controller.reconcile(False, True)
        self.assertFalse(status["active"])
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.25")
        self.assertNotIn("fullscreen_scaling", self.store.load())

    def test_failure_sets_pending_and_retries_apply_and_restore(self):
        runner, controller = self.controller()
        runner.fail_set = True
        status = controller.reconcile(True, True)
        self.assertTrue(status["pending"])
        self.assertFalse(status["active"])
        self.assertIn("apply failed", status["error"])
        self.assertEqual(self.store.load(), {})
        runner.fail_set = False
        status = controller.reconcile(True, True)
        self.assertFalse(status["pending"])
        self.assertTrue(status["active"])
        self.assertEqual(runner.current_scale(), "1")
        # Restore failure keeps saved state and retries.
        runner.fail_set = True
        status = controller.reconcile(False, True)
        self.assertTrue(status["pending"])
        self.assertTrue(status["active"])
        self.assertIn("restore failed", status["error"])
        self.assertIn("fullscreen_scaling", self.store.load())
        runner.fail_set = False
        status = controller.reconcile(False, True)
        self.assertFalse(status["pending"])
        self.assertFalse(status["active"])
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertNotIn("fullscreen_scaling", self.store.load())

    def test_restore_saved_state_for_stop_and_uninstall(self):
        runner, controller = self.controller()
        controller.reconcile(True, True)
        runner.fail_set = True
        with self.assertLogs("tm2119-power", level="WARNING"):
            self.assertFalse(controller.restore_saved_state())
        self.assertIn("fullscreen_scaling", self.store.load())
        runner.fail_set = False
        runner.commands.clear()
        self.assertTrue(controller.restore_saved_state())
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertNotIn("fullscreen_scaling", self.store.load())
        self.assertEqual(len(runner.sets()), 1)
        self.assertFalse(controller.restore_saved_state())

    def test_restore_saved_state_with_manual_change_clears_without_overwrite(self):
        runner, controller = self.controller()
        controller.reconcile(True, True)
        runner.logicals[0]["scale"] = "1.25"
        runner.commands.clear()
        self.assertTrue(controller.restore_saved_state())
        self.assertEqual(runner.sets(), [])
        self.assertEqual(runner.current_scale(), "1.25")
        self.assertNotIn("fullscreen_scaling", self.store.load())


class CombinedRefreshScalingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = JsonStateStore(Path(self.temp.name) / "runtime.json")

    def tearDown(self):
        self.temp.cleanup()

    def coordinator(self, runner):
        refresh = RefreshController(runner, self.store)
        scaling = FullscreenScalingController(runner, self.store)
        from tm2119_power.side_effects import (
            BrightnessController, PpdActionController, UsbAutosuspendController,
            XrayTimerController,
        )
        class Stub:
            pending = False
            def reconcile(self, *args): return {}
            def status(self): return {"active": False, "pending": False}
        return refresh, scaling, SideEffectCoordinator(
            refresh=refresh,
            scaling=scaling,
            brightness=Stub(),
            usb=Stub(),
            xray=Stub(),
            ppd_action=Stub(),
        )

    def test_60hz_and_scale_one_compose_then_both_restore(self):
        runner = StatefulGdctl(SINGLE_LAYOUT)
        refresh, scaling, coordinator = self.coordinator(runner)
        config = PolicyConfig(
            refresh_60hz_battery=True,
            game_disable_fractional_scaling=True,
        )
        coordinator.set_optimizulina_state(
            active=True, fullscreen=True, sensor_available=True
        )
        status = coordinator.reconcile(True, config)
        self.assertTrue(status["refresh"]["active"])
        self.assertTrue(status["scaling"]["active"])
        self.assertEqual(runner.current_mode(), "2880x1800@60.001")
        self.assertEqual(runner.current_scale(), "1")
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")
        sets = runner.sets()
        self.assertEqual(len(sets), 2)
        self.assertIn("2880x1800@60.001", sets[0])
        self.assertIn("1.6666666269302368", sets[0])
        self.assertIn("--color-mode", sets[0])
        self.assertIn("--rgb-range", sets[0])
        self.assertIn("2880x1800@60.001", sets[1])
        self.assertIn("1", sets[1])
        self.assertIn("bt2100", sets[1])
        # Idle repeated reconcile does not re-run gdctl set.
        runner.commands.clear()
        coordinator.reconcile(True, config)
        self.assertEqual(runner.sets(), [])
        # Alt-tab (fullscreen loss) and unplug AC: mode and scale both restore
        # without either controller overwriting the other's field.
        runner.commands.clear()
        status = coordinator.reconcile(False, config, fullscreen=False)
        self.assertFalse(status["refresh"]["active"])
        self.assertFalse(status["scaling"]["active"])
        self.assertEqual(runner.current_mode(), "2880x1800@90.001")
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")
        sets = runner.sets()
        self.assertEqual(len(sets), 2)
        self.assertIn("2880x1800@90.001", sets[0])
        self.assertIn("2880x1800@90.001", sets[1])
        self.assertIn("1.6666666269302368", sets[1])
        self.assertNotIn("refresh", self.store.load())
        self.assertNotIn("fullscreen_scaling", self.store.load())

    def test_stop_restore_all_restores_both_effects(self):
        runner = StatefulGdctl(SINGLE_LAYOUT)
        refresh, scaling, coordinator = self.coordinator(runner)
        config = PolicyConfig(
            refresh_60hz_battery=True,
            game_disable_fractional_scaling=True,
        )
        coordinator.set_optimizulina_state(
            active=True, fullscreen=True, sensor_available=True
        )
        coordinator.reconcile(True, config)
        self.assertEqual(runner.current_mode(), "2880x1800@60.001")
        self.assertEqual(runner.current_scale(), "1")
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")
        runner.commands.clear()
        status = coordinator.restore_all()
        self.assertFalse(status["refresh"]["active"])
        self.assertFalse(status["scaling"]["active"])
        self.assertEqual(runner.current_mode(), "2880x1800@90.001")
        self.assertEqual(runner.current_scale(), "1.6666666269302368")
        self.assertEqual(runner.current_color_mode(), "bt2100")
        self.assertEqual(runner.current_rgb_range(), "auto")
        self.assertEqual(len(runner.sets()), 2)
        self.assertEqual(self.store.load(), {})


if __name__ == "__main__":
    unittest.main()
