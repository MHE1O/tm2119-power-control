import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import (
    PolicyConfig,
    PolicyConfigError,
    load_policy_config,
    parse_policy_text,
    render_policy_text,
    save_policy_config,
    validate_policy_values,
)
from tm2119_power.policy import PolicyEngine


class PolicyConfigTests(unittest.TestCase):
    def test_defaults_match_specification(self):
        config = PolicyConfig()
        self.assertTrue(config.automatic_policy)
        self.assertEqual(config.ac_profile, "balanced")
        self.assertEqual(config.battery_profile, "power-saver")
        self.assertFalse(config.remember_user_profile)
        self.assertEqual(config.performance_apps, ())
        self.assertTrue(config.low_battery_enabled)
        self.assertEqual(config.low_battery_threshold, 20)
        self.assertFalse(config.refresh_60hz_battery)
        self.assertFalse(config.brightness_cap_enabled)
        self.assertEqual(config.brightness_cap_percent, 80)
        self.assertTrue(config.usb_autosuspend_enabled)
        self.assertEqual(config.usb_autosuspend_devices, ("046d:c52f", "05e3:0749"))
        self.assertEqual(config.usb_autosuspend_exclusions, ())
        self.assertTrue(config.xray_timer_enabled)
        self.assertEqual(config.xray_timer_battery_interval, 30)
        self.assertTrue(config.idle_inhibition_enabled)
        self.assertFalse(config.amdgpu_dpm_enabled)
        self.assertFalse(config.game_disable_fractional_scaling)
        self.assertEqual(config.activity_grace_seconds, 3)
        self.assertEqual(config.ec_poll_interval_seconds, 2)

    def test_roundtrip_file_and_missing_file_defaults(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "policy.conf"
            self.assertEqual(load_policy_config(path), PolicyConfig())
            config = PolicyConfig(
                ac_profile="performance",
                battery_profile="balanced",
                remember_user_profile=True,
                performance_apps=("com.example.Game", "org.gnome.Calculator"),
                low_battery_threshold=15,
                brightness_cap_enabled=True,
                brightness_cap_percent=65,
                usb_autosuspend_exclusions=("046d:c52f",),
                xray_timer_battery_interval=45,
                amdgpu_dpm_enabled=False,
                game_disable_fractional_scaling=True,
                activity_grace_seconds=5,
            )
            save_policy_config(config, path)
            self.assertEqual(load_policy_config(path), config)
            text = render_policy_text(config)
            self.assertEqual(parse_policy_text(text), config)
            self.assertIn("performance_apps = com.example.Game, org.gnome.Calculator", text)
            self.assertIn("automatic_policy = true", text)
            self.assertIn("game_disable_fractional_scaling = true", text)

    def test_environment_overrides_config_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "custom.conf"
            path.write_text("ac_profile = performance\nlow_battery_threshold = 30\n")
            with self._env({"TM2119_POLICY_CONFIG": str(path)}):
                config = load_policy_config()
            self.assertEqual(config.ac_profile, "performance")
            self.assertEqual(config.low_battery_threshold, 30)
            self.assertEqual(config.battery_profile, "power-saver")

    def test_malformed_and_invalid_files_raise(self):
        cases = [
            "not a key value line\n",
            "ac_profile = balanced\nac_profile = performance\n",
            "unknown_key = 1\n",
            "automatic_policy = maybe\n",
            "low_battery_threshold = 101\n",
            "low_battery_threshold = -1\n",
            "brightness_cap_percent = 0\n",
            "ac_profile = turbo\n",
            "usb_autosuspend_devices = nope\n",
            "performance_apps = foo/bar\n",
            "xray_timer_battery_interval = 0\n",
        ]
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(PolicyConfigError):
                    parse_policy_text(text)

    def test_validation_rejects_bad_types_and_unknown_keys(self):
        for payload in (
            {"automatic_policy": 1},
            {"low_battery_threshold": "20"},
            {"low_battery_threshold": True},
            {"low_battery_threshold": 101},
            {"brightness_cap_percent": 0},
            {"game_disable_fractional_scaling": "yes"},
            {"game_disable_fractional_scaling": 1},
            {"ac_profile": "turbo"},
            {"performance_apps": "com.example.App"},
            {"performance_apps": ["bad/id"]},
            {"usb_autosuspend_devices": ["046d-c52f"]},
            {"nope": True},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(PolicyConfigError):
                    validate_policy_values(payload, partial=True)

    def test_validation_normalizes_usb_ids_and_deduplicates_lists(self):
        normalized = validate_policy_values(
            {
                "usb_autosuspend_devices": ["046D:C52F", "046d:c52f", "05E3:0749"],
                "performance_apps": ["com.example.App", "com.example.App"],
            },
            partial=True,
        )
        self.assertEqual(normalized["usb_autosuspend_devices"], ("046d:c52f", "05e3:0749"))
        self.assertEqual(normalized["performance_apps"], ("com.example.App",))

    def test_fractional_scaling_switch_rejects_invalid_file_values(self):
        with self.assertRaises(PolicyConfigError):
            parse_policy_text("game_disable_fractional_scaling = maybe\n")
        config = parse_policy_text("game_disable_fractional_scaling = yes\n")
        self.assertTrue(config.game_disable_fractional_scaling)

    def _env(self, values):
        original = {key: os.environ.get(key) for key in values}

        class Context:
            def __enter__(self):
                os.environ.update(values)

            def __exit__(self, *_args):
                for key, value in original.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

        return Context()


class PolicyEngineProfileTests(unittest.TestCase):
    def test_ac_defaults_balanced_and_battery_defaults_power_saver(self):
        engine = PolicyEngine(power_source="ac")
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertEqual(decision.active_source, "automatic-ac")
        self.assertTrue(decision.side_effects)

        engine.set_power_source("battery", 80)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertEqual(decision.active_source, "automatic-battery")

    def test_automatic_policy_disabled_leaves_profile_and_releases_holds(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["100"])
        engine.set_own_hold_active(True)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertTrue(decision.need_hold)

        engine.replace_config(PolicyConfig(automatic_policy=False))
        decision = engine.evaluate()
        self.assertIsNone(decision.desired_profile)
        self.assertEqual(decision.active_source, "disabled")
        self.assertFalse(decision.need_hold)
        self.assertTrue(decision.release_hold)
        self.assertFalse(decision.side_effects)
        self.assertFalse(decision.inhibition)

        # Manual controls still work while automation is disabled.
        decision = engine.manual_selection("balanced", "cli")
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertEqual(decision.write_profile, "balanced")
        self.assertTrue(decision.manual_apply)

    def test_manual_selection_remembered_persists_in_config(self):
        engine = PolicyEngine(PolicyConfig(remember_user_profile=True), power_source="ac")
        decision = engine.manual_selection("performance", "cli")
        self.assertTrue(decision.recorded_manual)
        self.assertTrue(decision.persist_config)
        self.assertEqual(engine.config.ac_profile, "performance")
        self.assertEqual(decision.desired_profile, "performance")

        engine.set_power_source("battery", 90)
        self.assertEqual(engine.evaluate().desired_profile, "power-saver")
        engine.set_power_source("ac", 90)
        self.assertEqual(engine.evaluate().desired_profile, "performance")

    def test_unremembered_manual_selection_is_temporary_and_survives_restart(self):
        engine = PolicyEngine(power_source="battery", battery_percentage=80)
        decision = engine.manual_selection("balanced", "fn+k")
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertEqual(engine.evaluate().desired_profile, "balanced")
        snapshot = engine.snapshot_state()

        restarted = PolicyEngine(power_source="battery", battery_percentage=80)
        self.assertTrue(restarted.restore_snapshot(snapshot))
        self.assertEqual(restarted.evaluate().desired_profile, "balanced")

        # A power-source transition clears the temporary selection.
        restarted.set_power_source("ac", 80)
        self.assertEqual(restarted.evaluate().desired_profile, "balanced")
        restarted.set_power_source("battery", 80)
        self.assertEqual(restarted.evaluate().desired_profile, "power-saver")

        # Snapshot from a different source is ignored.
        other = PolicyEngine(power_source="ac")
        self.assertFalse(other.restore_snapshot(snapshot))

    def test_ec_only_change_is_treated_as_manual_selection(self):
        engine = PolicyEngine(power_source="battery", battery_percentage=70)
        decision = engine.manual_selection("balanced", "ec")
        self.assertTrue(decision.recorded_manual)
        self.assertEqual(decision.base_profile, "balanced")
        self.assertEqual(decision.desired_profile, "balanced")


class PolicyEngineGameTests(unittest.TestCase):
    def test_game_on_ac_holds_performance_and_game_exit_restores_base(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertTrue(decision.need_hold)
        self.assertEqual(decision.active_source, "game-ac")
        self.assertTrue(decision.inhibition)

        engine.set_activity(False)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertFalse(decision.need_hold)
        self.assertTrue(decision.release_hold)
        self.assertFalse(decision.inhibition)

    def test_game_on_battery_does_not_change_profile(self):
        engine = PolicyEngine(power_source="battery", battery_percentage=80)
        engine.manual_selection("balanced", "cli")
        engine.set_activity(True, ["123"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertFalse(decision.need_hold)
        self.assertTrue(decision.inhibition)

    def test_unplug_and_plug_during_game(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        self.assertTrue(engine.evaluate().need_hold)
        engine.set_power_source("battery", 80)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertFalse(decision.need_hold)
        engine.set_power_source("ac", 80)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertTrue(decision.need_hold)

    def test_manual_selection_during_game_releases_hold_and_suppresses_rehold(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        engine.evaluate()
        engine.set_own_hold_active(True)
        engine.note_effective_profile("performance")
        decision = engine.manual_selection("balanced", "fn+k", effective_profile="performance", holds_active=True)
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertEqual(decision.write_profile, "balanced")
        self.assertTrue(decision.manual_apply)
        self.assertFalse(decision.need_hold)
        self.assertTrue(decision.suppressed_activity)
        self.assertEqual(engine.base_profile, "balanced")
        self.assertEqual(engine.evaluate().desired_profile, "balanced")

        # Next activation can re-trigger after activity ends.
        engine.set_activity(False)
        engine.set_activity(True, ["456"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertTrue(decision.need_hold)

    def test_manual_selection_matching_active_hold_is_recorded_without_writing(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        engine.evaluate()
        engine.set_own_hold_active(True)
        engine.note_effective_profile("performance")
        for source in ("cli", "fn+k"):
            with self.subTest(source=source):
                decision = engine.manual_selection("performance", source, effective_profile="performance", holds_active=True)
                self.assertTrue(decision.recorded_manual)
                self.assertIsNone(decision.write_profile)
                self.assertFalse(decision.manual_apply)
                self.assertTrue(decision.need_hold)
                self.assertEqual(engine.base_profile, "performance")

    def test_quick_settings_matching_held_profile_is_ppd_noop(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        engine.evaluate()
        engine.set_own_hold_active(True)
        engine.note_effective_profile("performance")
        decision = engine.manual_selection("performance", "gnome", effective_profile="performance", holds_active=True)
        self.assertTrue(decision.no_op)
        self.assertFalse(decision.recorded_manual)
        self.assertIsNone(decision.write_profile)
        self.assertEqual(engine.base_profile, "balanced")

    def test_quick_settings_different_profile_releases_hold_and_updates_base(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        engine.evaluate()
        engine.set_own_hold_active(True)
        engine.note_effective_profile("performance")
        decision = engine.manual_selection("balanced", "gnome", effective_profile="performance", holds_active=True)
        self.assertFalse(decision.no_op)
        self.assertTrue(decision.recorded_manual)
        self.assertFalse(decision.need_hold)
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertEqual(engine.base_profile, "balanced")

    def test_performance_apps_override_only_on_ac(self):
        config = PolicyConfig(performance_apps=("com.example.Game",))
        engine = PolicyEngine(config, power_source="ac")
        engine.set_activity(False, (), True, ["com.example.Game"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertTrue(decision.need_hold)
        self.assertEqual(decision.active_source, "performance-app-ac")

        engine.set_power_source("battery", 80)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertFalse(decision.need_hold)

    def test_empty_performance_apps_list_has_no_effect(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(False, (), True, ["com.example.Game"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertFalse(decision.need_hold)


class PolicyEngineLowBatteryTests(unittest.TestCase):
    def test_threshold_triggers_power_saver_on_battery(self):
        engine = PolicyEngine(
            PolicyConfig(battery_profile="balanced"),
            power_source="battery",
            battery_percentage=50,
        )
        self.assertEqual(engine.evaluate().desired_profile, "balanced")
        engine.set_battery_percentage(20)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertTrue(decision.low_battery_active)

    def test_disabled_low_battery_rule_uses_battery_base(self):
        engine = PolicyEngine(
            PolicyConfig(low_battery_enabled=False, battery_profile="balanced"),
            power_source="battery",
            battery_percentage=10,
        )
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertFalse(decision.low_battery_active)

    def test_configurable_threshold(self):
        engine = PolicyEngine(
            PolicyConfig(battery_profile="balanced", low_battery_threshold=30),
            power_source="battery",
            battery_percentage=25,
        )
        self.assertEqual(engine.evaluate().desired_profile, "power-saver")
        engine.replace_config(
            PolicyConfig(battery_profile="balanced", low_battery_threshold=20)
        )
        self.assertEqual(engine.evaluate().desired_profile, "balanced")
        engine.replace_config(
            PolicyConfig(battery_profile="balanced", low_battery_threshold=25)
        )
        self.assertEqual(engine.evaluate().desired_profile, "power-saver")

    def test_ac_clears_override_and_unplug_rearms(self):
        engine = PolicyEngine(power_source="battery", battery_percentage=15)
        decision = engine.evaluate()
        self.assertTrue(decision.low_battery_active)
        engine.set_power_source("ac", 15)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertFalse(decision.low_battery_active)
        engine.set_power_source("battery", 15)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertTrue(decision.low_battery_active)

    def test_game_at_low_battery_warns_once_and_applies_after_exit(self):
        engine = PolicyEngine(
            PolicyConfig(battery_profile="balanced"),
            power_source="battery",
            battery_percentage=21,
        )
        engine.set_activity(True, ["123"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertFalse(decision.low_battery_warning)
        self.assertFalse(engine.low_battery_pending_after_game())

        engine.set_battery_percentage(20)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertTrue(decision.low_battery_warning)
        self.assertFalse(decision.low_battery_active)
        self.assertTrue(engine.low_battery_pending_after_game())
        # Warning is not repeated.
        decision = engine.evaluate()
        self.assertFalse(decision.low_battery_warning)

        engine.set_activity(False)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertTrue(decision.low_battery_active)

    def test_manual_choice_wins_for_discharge_and_rearms_after_ac_cycle(self):
        engine = PolicyEngine(power_source="battery", battery_percentage=10)
        decision = engine.evaluate()
        self.assertTrue(decision.low_battery_active)
        decision = engine.manual_selection("balanced", "fn+k")
        self.assertEqual(decision.desired_profile, "balanced")
        self.assertTrue(decision.recorded_manual)
        self.assertEqual(engine.evaluate().desired_profile, "balanced")
        self.assertFalse(engine.evaluate().low_battery_active)

        engine.set_battery_percentage(5)
        self.assertEqual(engine.evaluate().desired_profile, "balanced")

        engine.set_power_source("ac", 5)
        engine.set_power_source("battery", 5)
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertTrue(decision.low_battery_active)

    def test_master_toggle_off_clears_low_battery_automation(self):
        config = PolicyConfig()
        engine = PolicyEngine(config, power_source="battery", battery_percentage=10)
        self.assertTrue(engine.evaluate().low_battery_active)
        engine.replace_config(PolicyConfig(automatic_policy=False))
        decision = engine.evaluate()
        self.assertIsNone(decision.desired_profile)
        self.assertFalse(decision.low_battery_active)
        self.assertFalse(decision.side_effects)


class PolicyEngineExternalHoldTests(unittest.TestCase):
    def test_external_power_saver_hold_wins_over_game_performance_and_releases(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_activity(True, ["123"])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertTrue(decision.need_hold)
        engine.set_own_hold_active(True)
        engine.set_external_holds([{
            "application_id": "other-app",
            "profile": "power-saver",
            "reason": "external",
        }])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "power-saver")
        self.assertEqual(decision.active_source, "external-hold")
        self.assertTrue(decision.external_hold_active)
        self.assertTrue(decision.need_hold)
        self.assertEqual(engine.base_profile, "balanced")

        engine.set_external_holds([])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertEqual(decision.active_source, "game-ac")
        self.assertEqual(engine.base_profile, "balanced")

    def test_external_hold_is_not_recorded_as_manual_base(self):
        engine = PolicyEngine(power_source="ac")
        engine.set_external_holds([{
            "application_id": "other-app",
            "profile": "performance",
            "reason": "external",
        }])
        decision = engine.evaluate()
        self.assertEqual(decision.desired_profile, "performance")
        self.assertEqual(decision.active_source, "external-hold")
        self.assertEqual(engine.base_profile, "balanced")
        self.assertEqual(engine.manual_base, {})
