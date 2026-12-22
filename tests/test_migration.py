import json
import os
import pwd
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.state import JsonStateStore
from tm2119_power.migration import (
    _parse_gvariant_bool,
    _parse_gvariant_string,
    _parse_gvariant_strv,
    parse_powerprofiles_actions,
)


FAKE_SYSTEMCTL = r"""#!/usr/bin/env bash
echo "systemctl $*" >> "$TM2119_TEST_LOG"
if [ "$1" = "cat" ] && [ "$2" = "falcond.service" ]; then
  if [ -f "$TM2119_TEST_DIR/falcond_present" ]; then echo "[Unit]"; exit 0; else exit 1; fi
fi
if [ "$1" = "cat" ] && [ "$2" = "xray-failover.timer" ]; then
  if [ -f "$TM2119_TEST_DIR/xray_present" ]; then echo "[Timer]"; exit 0; else echo "No files found for xray-failover.timer." >&2; exit 1; fi
fi
if [ "$1" = "is-enabled" ]; then
  cat "$TM2119_TEST_DIR/falcond_enabled_state" 2>/dev/null || echo disabled
  exit 0
fi
if [ "$1" = "is-active" ]; then
  cat "$TM2119_TEST_DIR/falcond_active_state" 2>/dev/null || echo inactive
  exit 0
fi
if [ -f "$TM2119_TEST_DIR/falcond_missing" ]; then
  case "$1" in enable|start) echo "Failed to enable/start unit: not found" >&2; exit 1;; esac
fi
exit 0
"""

FAKE_GSETTINGS = r"""#!/usr/bin/env bash
echo "gsettings $*" >> "$TM2119_TEST_LOG"
while [ "$1" = "--schemadir" ]; do shift 2; done
op="$1"; schema="$2"; key="$3"
if [ "$op" = "get" ]; then
  file="$TM2119_TEST_DIR/gsettings_$key"
  if [ -f "$file" ]; then cat "$file"; exit 0; fi
  exit 1
else
  if [ -f "$TM2119_TEST_DIR/gsettings_fail_set" ]; then
    echo "schema not found" >&2; exit 1
  fi
  echo "$4" > "$TM2119_TEST_DIR/gsettings_$key"
  exit 0
fi
"""

FAKE_GNOME_EXTENSIONS = r"""#!/usr/bin/env bash
echo "gnome-extensions $*" >> "$TM2119_TEST_LOG"
case "$1" in
  list)
    if [ "$2" = "--enabled" ]; then
      if [ -f "$TM2119_TEST_DIR/auto_ext_present" ] && [ "$(cat "$TM2119_TEST_DIR/auto_ext_enabled" 2>/dev/null)" = "1" ]; then
        echo "auto-power-profile@dmy3k.github.io"
      fi
    else
      if [ -f "$TM2119_TEST_DIR/auto_ext_present" ]; then
        echo "auto-power-profile@dmy3k.github.io"
      fi
    fi
    exit 0
    ;;
  disable)
    echo 0 > "$TM2119_TEST_DIR/auto_ext_enabled"
    exit 0
    ;;
  enable)
    echo 1 > "$TM2119_TEST_DIR/auto_ext_enabled"
    exit 0
    ;;
esac
exit 0
"""

FAKE_POWERPROFILESCTL = r"""#!/usr/bin/env bash
echo "powerprofilesctl $*" >> "$TM2119_TEST_LOG"
case "$1" in
  list-actions)
    if [ -f "$TM2119_TEST_DIR/amdgpu_dpm_supported" ]; then
      echo "Name: amdgpu_dpm"
      echo "Description: Adjust GPU dynamic power management"
      enabled="$(cat "$TM2119_TEST_DIR/amdgpu_dpm_enabled" 2>/dev/null || echo False)"
      echo "Enabled: $enabled"
    fi
    echo "Name: trickle_charge"
    echo "Description: Configure power supply to trickle charge"
    echo "Enabled: True"
    exit 0
    ;;
  configure-action)
    action="$2"
    if [ "$3" = "--enable" ]; then
      echo True > "$TM2119_TEST_DIR/${action}_enabled"
    else
      echo False > "$TM2119_TEST_DIR/${action}_enabled"
    fi
    exit 0
    ;;
esac
exit 0
"""

FAKE_GDCTL = r"""#!/usr/bin/env bash
echo "gdctl $*" >> "$TM2119_TEST_LOG"
case " $* " in
  *" -p "*)
cat <<'EOF'
Monitors:
└──Monitor eDP-1 (Built-in display)
   ├──Vendor: SDC
   ├──Product: 0x416a
   ├──Current mode
   │   └──2880x1800@90.001
   └──Properties: (7)
       ├──is-builtin ⇒  yes
       ├──color-mode ⇒  bt2100
       ├──supported-color-modes ⇒  [default, sdr-native, bt2100]
       └──rgb-range ⇒  auto

Logical monitors:
└──Logical monitor #1
   ├──Position: (0, 0)
   ├──Scale: 1.0
   ├──Transform: normal
   ├──Primary: yes
   └──Monitors: (1)
       └──eDP-1 (Built-in display)
EOF
    ;;
  *" --modes "*)
cat <<'EOF'
Monitors:
└──Monitor eDP-1 (Built-in display)
   ├──Current mode
   │   └──2880x1800@90.001
   └──Modes (2)
       ├──2880x1800@90.001
       └──2880x1800@60.001

Logical monitors:
└──Logical monitor #1
   ├──Position: (0, 0)
   ├──Scale: 1.0
   ├──Transform: normal
   ├──Primary: yes
   └──Monitors: (1)
       └──eDP-1 (Built-in display)
EOF
    ;;
  *)
cat <<'EOF'
Monitors:
└──Monitor eDP-1 (Built-in display)
   ├──Current mode
   │   └──2880x1800@90.001

Logical monitors:
└──Logical monitor #1
   ├──Position: (0, 0)
   ├──Scale: 1.0
   ├──Transform: normal
   ├──Primary: yes
   └──Monitors: (1)
       └──eDP-1 (Built-in display)
EOF
    ;;
esac
exit 0
"""


class MigrationFixture:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "state"
        self.state.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.ext_dir = (
            self.home
            / ".local/share/gnome-shell/extensions/auto-power-profile@dmy3k.github.io"
        )
        (self.ext_dir / "schemas").mkdir(parents=True)
        self.log = self.root / "commands.log"
        self.log.write_text("")
        self.config_path = self.root / "etc/policy.conf"
        self.conflict_path = self.root / "data/conflict.json"
        self.runtime_path = self.root / "data/runtime-state.json"
        self.ppd_state_path = self.root / "data/ppd-state.ini"
        self.ppd_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.ppd_state_path.write_text(
            "[State]\nProfile=balanced\n\n[Actions]\ntrickle_charge=true\namdgpu_dpm=false\n"
        )
        self.gpu_dpm = self.root / "gpu_dpm_force_performance_level"
        self.gpu_dpm.write_text("auto\n")
        self.dropin_dir = self.root / "systemd/xray-failover.timer.d"
        self.backlight_root = self.root / "backlight"
        self.backlight = self.backlight_root / "amdgpu_bl1"
        self.backlight.mkdir(parents=True)
        (self.backlight / "max_brightness").write_text("400000\n")
        (self.backlight / "brightness").write_text("400000\n")
        self.usb_root = self.root / "usb"
        self.usb_device = self.usb_root / "8-1.1"
        (self.usb_device / "power").mkdir(parents=True)
        (self.usb_device / "idVendor").write_text("046d\n")
        (self.usb_device / "idProduct").write_text("c52f\n")
        (self.usb_device / "power" / "control").write_text("on\n")
        self.write_fake("systemctl", FAKE_SYSTEMCTL)
        self.write_fake("gsettings", FAKE_GSETTINGS)
        self.write_fake("gnome-extensions", FAKE_GNOME_EXTENSIONS)
        self.write_fake("powerprofilesctl", FAKE_POWERPROFILESCTL)
        self.write_fake("gdctl", FAKE_GDCTL)
        self.set_gsetting("ac", "'balanced'")
        self.set_gsetting("bat", "'power-saver'")
        self.set_gsetting("remember-user-profile", "false")
        self.set_gsetting("performance-apps", "['com.example.Game']")
        self.set_gsetting("performance-apps-ac", "'performance'")
        self.set_gsetting("performance-apps-bat", "'performance'")
        self.set_gsetting("weak-adapter-protection", "false")
        self.set_gsetting("power-saver-profile-on-low-battery", "true")

    def write_fake(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def set_gsetting(self, key, value):
        (self.state / f"gsettings_{key}").write_text(value)

    def get_gsetting(self, key):
        return (self.state / f"gsettings_{key}").read_text().strip()

    def enable_falcond(self, present=True, enabled="enabled", active="active"):
        if present:
            (self.state / "falcond_present").write_text("1")
        else:
            (self.state / "falcond_present").unlink(missing_ok=True)
        (self.state / "falcond_enabled_state").write_text(enabled)
        (self.state / "falcond_active_state").write_text(active)

    def enable_auto_extension(self, present=True, enabled=True):
        if present:
            (self.state / "auto_ext_present").write_text("1")
        else:
            (self.state / "auto_ext_present").unlink(missing_ok=True)
        (self.state / "auto_ext_enabled").write_text("1" if enabled else "0")

    def enable_ppd_action(self, supported=True, enabled=False):
        if supported:
            (self.state / "amdgpu_dpm_supported").write_text("1")
        else:
            (self.state / "amdgpu_dpm_supported").unlink(missing_ok=True)
        (self.state / "amdgpu_dpm_enabled").write_text("True" if enabled else "False")

    def enable_xray_timer(self, present=True):
        if present:
            (self.state / "xray_present").write_text("1")
        else:
            (self.state / "xray_present").unlink(missing_ok=True)

    def env(self):
        return {
            "PATH": f"{self.bin}:{os.environ.get('PATH', '')}",
            "HOME": str(self.home),
            "TM2119_TEST_DIR": str(self.state),
            "TM2119_TEST_LOG": str(self.log),
            "TM2119_POLICY_CONFIG": str(self.config_path),
            "TM2119_CONFLICT_STATE": str(self.conflict_path),
            "TM2119_RUNTIME_STATE": str(self.runtime_path),
            "TM2119_PPD_STATE_FILE": str(self.ppd_state_path),
            "TM2119_GPU_DPM_PATHS": str(self.gpu_dpm),
            "TM2119_XRAY_DROPIN_DIR": str(self.dropin_dir),
            "TM2119_BACKLIGHT_DIR": str(self.backlight_root),
            "TM2119_USB_SYSFS": str(self.usb_root),
            "PYTHONPATH": str(ROOT / "power"),
        }

    def run(self, action):
        env = self.env()
        result = subprocess.run(
            [
                sys.executable, "-m", "tm2119_power.migration", action,
                "--desktop-user", pwd.getpwuid(os.getuid()).pw_name,
                "--auto-power-ext-dir", str(self.ext_dir),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.logged = self.log.read_text()
        return result

    def cleanup(self):
        self.temp.cleanup()


class MigrationRunnerTests(unittest.TestCase):
    def test_migration_resolves_desktop_identity_before_building_runner(self):
        from unittest.mock import patch
        from tm2119_power.migration import CommandRunner, ConflictMigration
        current = pwd.getpwuid(os.getuid())
        migration = ConflictMigration(
            desktop_user=current.pw_name,
            config_path="/tmp/unused-policy.conf",
            conflict_store=JsonStateStore("/tmp/unused-conflict.json"),
            runtime_store=JsonStateStore("/tmp/unused-runtime.json"),
        )
        self.assertEqual(migration.runner.desktop_user, current.pw_name)
        self.assertEqual(migration.runner.desktop_home, current.pw_dir)
        self.assertEqual(migration.runner.desktop_uid, current.pw_uid)
        with patch("tm2119_power.migration.os.geteuid", return_value=0):
            prefix = CommandRunner(
                current.pw_name, current.pw_dir, current.pw_uid
            )._desktop_prefix()
        self.assertEqual(prefix[:3], ["runuser", "-u", current.pw_name])
        self.assertIn(f"HOME={current.pw_dir}", prefix)
        self.assertIn(f"XDG_RUNTIME_DIR=/run/user/{current.pw_uid}", prefix)

    def test_migration_parsing_helpers_still_work(self):
        self.assertEqual(_parse_gvariant_string("'balanced'"), "balanced")


class PpdStatePersistenceTests(unittest.TestCase):
    def test_persist_ppd_action_state_updates_existing_and_adds_missing(self):
        import tempfile
        from tm2119_power.migration import persist_ppd_action_state
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.ini"
            path.write_text(
                "[State]\nProfile=balanced\n\n[Actions]\n"
                "trickle_charge=true\namdgpu_dpm=true\n"
            )
            self.assertTrue(persist_ppd_action_state("amdgpu_dpm", False, path))
            text = path.read_text()
            self.assertIn("amdgpu_dpm=false", text)
            self.assertIn("trickle_charge=true", text)
            self.assertIn("Profile=balanced", text)

            path2 = Path(temporary) / "state2.ini"
            path2.write_text("[State]\nProfile=balanced\n\n[Actions]\ntrickle_charge=true\n")
            self.assertTrue(persist_ppd_action_state("amdgpu_dpm", True, path2))
            self.assertIn("amdgpu_dpm=true", path2.read_text())
            self.assertTrue(persist_ppd_action_state("amdgpu_dpm", False, path2))
            self.assertIn("amdgpu_dpm=false", path2.read_text())
            self.assertFalse(
                persist_ppd_action_state("amdgpu_dpm", False, Path(temporary) / "missing.ini")
            )


class MigrationParsingTests(unittest.TestCase):
    def test_gvariant_parsers(self):
        self.assertEqual(_parse_gvariant_string("'balanced'"), "balanced")
        self.assertIs(_parse_gvariant_bool("true"), True)
        self.assertIs(_parse_gvariant_bool("false"), False)
        self.assertIsNone(_parse_gvariant_bool("maybe"))
        self.assertEqual(
            _parse_gvariant_strv("['com.example.App', 'org.gnome.Calc']"),
            ["com.example.App", "org.gnome.Calc"],
        )
        self.assertEqual(_parse_gvariant_strv("@as []"), [])

    def test_powerprofiles_actions_parser(self):
        text = (
            "Name: amdgpu_dpm\nDescription: DPM\nEnabled: True\n\n"
            "Name: trickle_charge\nDescription: Charge\nEnabled: False\n"
        )
        actions = parse_powerprofiles_actions(text)
        self.assertTrue(actions["amdgpu_dpm"]["enabled"])
        self.assertFalse(actions["trickle_charge"]["enabled"])


class MigrationInstallTests(unittest.TestCase):
    def setUp(self):
        self.fixture = MigrationFixture()
        self.fixture.enable_falcond(True, "enabled", "active")
        self.fixture.enable_auto_extension(True, True)
        self.fixture.enable_ppd_action(True, False)
        self.fixture.enable_xray_timer(True)
        # Non-default old profile settings and weak-adapter enabled should be reported.
        self.fixture.set_gsetting("performance-apps-ac", "'balanced'")
        self.fixture.set_gsetting("performance-apps-bat", "'power-saver'")
        self.fixture.set_gsetting("weak-adapter-protection", "true")

    def tearDown(self):
        self.fixture.cleanup()

    def test_install_records_migrates_masks_disables_and_enables_ppd_action(self):
        result = self.fixture.run("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout + result.stderr
        self.assertIn("weak-adapter-protection", output)
        self.assertIn("not migrated", output)
        self.assertIn("performance-apps-ac", output)
        self.assertIn("performance-apps-bat", output)

        self.assertTrue(self.fixture.config_path.is_file())
        text = self.fixture.config_path.read_text()
        self.assertIn("ac_profile = balanced", text)
        self.assertIn("battery_profile = power-saver", text)
        self.assertIn("performance_apps = com.example.Game", text)
        self.assertNotIn("weak_adapter", text)
        self.assertNotIn("weak_adapter_protection", text)

        conflict = json.loads(self.fixture.conflict_path.read_text())
        self.assertEqual(conflict["falcond"]["enabled"], True)
        self.assertEqual(conflict["falcond"]["active"], True)
        self.assertEqual(conflict["auto_power_profile"]["enabled"], True)
        self.assertEqual(conflict["gsd_low_battery"]["value"], True)
        self.assertEqual(conflict["amdgpu_dpm"]["enabled"], False)

        self.assertIn("systemctl stop falcond.service", self.fixture.logged)
        self.assertIn("systemctl disable falcond.service", self.fixture.logged)
        self.assertIn("systemctl mask falcond.service", self.fixture.logged)
        self.assertIn("gnome-extensions disable auto-power-profile@dmy3k.github.io", self.fixture.logged)
        self.assertIn("gsettings set org.gnome.settings-daemon.plugins.power power-saver-profile-on-low-battery false", self.fixture.logged)
        self.assertIn("amdgpu_dpm_enabled = false", text)
        self.assertNotIn("powerprofilesctl configure-action amdgpu_dpm --enable", self.fixture.logged)
        self.assertNotIn("amdgpu_panel_power", self.fixture.logged)
        self.assertEqual(self.fixture.get_gsetting("power-saver-profile-on-low-battery"), "false")

    def test_reinstall_preserves_policy_config_and_original_state(self):
        self.assertEqual(self.fixture.run("install").returncode, 0)
        # User changes policy and PPD state after install; edit config directly.
        text = self.fixture.config_path.read_text().replace(
            "ac_profile = balanced", "ac_profile = performance"
        ).replace(
            "amdgpu_dpm_enabled = false", "amdgpu_dpm_enabled = true"
        )
        self.fixture.config_path.write_text(text)
        self.fixture.enable_ppd_action(True, True)
        conflict_before = json.loads(self.fixture.conflict_path.read_text())
        self.fixture.log.write_text("")

        second = self.fixture.run("install")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("ac_profile = performance", self.fixture.config_path.read_text())
        self.assertIn("amdgpu_dpm_enabled = true", self.fixture.config_path.read_text())
        self.assertNotIn("ac_profile = balanced", self.fixture.config_path.read_text())
        conflict_after = json.loads(self.fixture.conflict_path.read_text())
        self.assertEqual(conflict_before, conflict_after)
        self.assertIn("systemctl mask falcond.service", self.fixture.logged)
        self.assertIn("gnome-extensions disable auto-power-profile@dmy3k.github.io", self.fixture.logged)
        self.assertIn("gsettings set org.gnome.settings-daemon.plugins.power power-saver-profile-on-low-battery false", self.fixture.logged)
        self.assertEqual(self.fixture.get_gsetting("power-saver-profile-on-low-battery"), "false")
        # Second install sees amdgpu_dpm already enabled; no need to flip it.
        self.assertNotIn("configure-action", self.fixture.logged)

    def test_fresh_install_without_conflicts_uses_defaults(self):
        fixture = MigrationFixture()
        try:
            fixture.enable_falcond(False)
            fixture.enable_auto_extension(False, False)
            fixture.enable_ppd_action(True, False)
            fixture.enable_xray_timer(True)
            # Remove extension directory too.
            import shutil
            shutil.rmtree(fixture.ext_dir)
            result = fixture.run("install")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("falcond.service absent", result.stdout)
            self.assertNotIn("systemctl mask falcond.service", fixture.logged)
            self.assertIn("ac_profile = balanced", fixture.config_path.read_text())
            self.assertIn("amdgpu_dpm_enabled = false", fixture.config_path.read_text())
            self.assertNotIn("powerprofilesctl configure-action amdgpu_dpm --enable", fixture.logged)
        finally:
            fixture.cleanup()

    def test_migration_without_extension_returns_existing_custom_config(self):
        import shutil
        from tm2119_power.migration import ConflictMigration

        fixture = MigrationFixture()
        try:
            shutil.rmtree(fixture.ext_dir)
            fixture.config_path.parent.mkdir(parents=True, exist_ok=True)
            fixture.config_path.write_text(
                "ac_profile = performance\n"
                "battery_profile = balanced\n"
                "brightness_cap_percent = 55\n"
            )
            migration = ConflictMigration(
                desktop_user=pwd.getpwuid(os.getuid()).pw_name,
                auto_power_ext_dir=fixture.ext_dir,
                config_path=fixture.config_path,
                conflict_store=JsonStateStore(fixture.conflict_path),
                runtime_store=JsonStateStore(fixture.runtime_path),
            )
            result = migration.migrate_auto_power_settings()
            self.assertEqual(result["ac_profile"], "performance")
            self.assertEqual(result["battery_profile"], "balanced")
            self.assertEqual(result["brightness_cap_percent"], 55)
            self.assertIn(
                "ac_profile = performance",
                fixture.config_path.read_text(),
            )
        finally:
            fixture.cleanup()

    def test_unsupported_ppd_action_is_not_configured(self):
        self.fixture.enable_ppd_action(supported=False)
        result = self.fixture.run("install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not supported", result.stdout)
        self.assertNotIn("configure-action amdgpu_dpm", self.fixture.logged)
        conflict = json.loads(self.fixture.conflict_path.read_text())
        self.assertNotIn("amdgpu_dpm", conflict)


class MigrationUninstallTests(unittest.TestCase):
    def setUp(self):
        self.fixture = MigrationFixture()
        self.fixture.enable_falcond(True, "enabled", "active")
        self.fixture.enable_auto_extension(True, True)
        self.fixture.enable_ppd_action(True, False)
        self.fixture.enable_xray_timer(True)
        self.assertEqual(self.fixture.run("install").returncode, 0)

    def tearDown(self):
        self.fixture.cleanup()

    def write_active_side_effects(self):
        # Activate side-effect state as the stopped/running daemon would have.
        (self.fixture.backlight / "brightness").write_text("320000\n")
        (self.fixture.usb_device / "power" / "control").write_text("auto\n")
        dropin = self.fixture.dropin_dir / "50-tm2119-battery.conf"
        dropin.parent.mkdir(parents=True, exist_ok=True)
        dropin.write_text("[Timer]\nOnUnitActiveSec=30s\n")
        state = {
            "refresh": {
                "active": True,
                "connector": "eDP-1",
                "prior_mode": "2880x1800@90.001",
                "target_mode": "2880x1800@60.001",
            },
            "fullscreen_scaling": {
                "active": True,
                "connector": "eDP-1",
                "prior_scale": "1.6666666269302368",
                "applied_scale": "1",
            },
            "brightness": {
                "devices": {
                    "amdgpu_bl1": {
                        "active": True,
                        "prior": 400000,
                        "target": 320000,
                        "max": 400000,
                        "percent": 80,
                    }
                }
            },
            "usb": {
                "devices": {
                    "8-1.1": {"id": "046d:c52f", "original": "on", "active": True}
                }
            },
            "xray": {"active": True, "interval": 30},
        }
        self.fixture.runtime_path.parent.mkdir(parents=True, exist_ok=True)
        self.fixture.runtime_path.write_text(json.dumps(state))
        return state

    def test_uninstall_restores_conflicts_and_side_effects_with_service_stopped(self):
        self.write_active_side_effects()
        # Enable PPD action to simulate daemon-managed state; prior recorded false.
        self.fixture.enable_ppd_action(True, True)
        self.fixture.gpu_dpm.write_text("low\n")
        result = self.fixture.run("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.fixture.backlight / "brightness").read_text().strip(), "400000")
        self.assertEqual((self.fixture.usb_device / "power" / "control").read_text().strip(), "on")
        self.assertFalse((self.fixture.dropin_dir / "50-tm2119-battery.conf").exists())
        self.assertEqual(self.fixture.gpu_dpm.read_text().strip(), "auto")
        self.assertIn("gdctl set", self.fixture.logged)
        self.assertIn("2880x1800@90.001", self.fixture.logged)
        self.assertIn("--color-mode bt2100", self.fixture.logged)
        self.assertIn("--rgb-range auto", self.fixture.logged)
        # Fullscreen scaling restore composes its prior scale into the current
        # layout while preserving the restored refresh mode.
        self.assertIn("1.6666666269302368", self.fixture.logged)
        scaling_sets = [
            line for line in self.fixture.logged.splitlines()
            if line.startswith("gdctl set") and "1.6666666269302368" in line
        ]
        self.assertTrue(scaling_sets)
        self.assertIn("2880x1800@90.001", scaling_sets[0])
        self.assertIn("systemctl unmask falcond.service", self.fixture.logged)
        self.assertIn("systemctl enable falcond.service", self.fixture.logged)
        self.assertIn("systemctl start falcond.service", self.fixture.logged)
        self.assertIn("gnome-extensions enable auto-power-profile@dmy3k.github.io", self.fixture.logged)
        self.assertEqual(self.fixture.get_gsetting("power-saver-profile-on-low-battery"), "true")
        self.assertIn("powerprofilesctl configure-action amdgpu_dpm --disable", self.fixture.logged)
        self.assertFalse(self.fixture.config_path.exists())
        self.assertFalse(self.fixture.conflict_path.exists())
        self.assertFalse(self.fixture.runtime_path.exists())
        self.assertNotIn("amdgpu_panel_power", self.fixture.logged)

    def test_previously_disabled_items_remain_disabled(self):
        fixture = MigrationFixture()
        try:
            fixture.enable_falcond(True, "disabled", "inactive")
            fixture.enable_auto_extension(True, False)
            fixture.enable_ppd_action(True, False)
            fixture.set_gsetting("power-saver-profile-on-low-battery", "false")
            fixture.conflict_path.parent.mkdir(parents=True, exist_ok=True)
            fixture.conflict_path.write_text(json.dumps({
                "falcond": {
                    "present": True, "enabled": False,
                    "enabled_state": "disabled", "active": False,
                    "active_state": "inactive",
                },
                "auto_power_profile": {"present": True, "enabled": False, "uuid": "auto-power-profile@dmy3k.github.io"},
                "gsd_low_battery": {"recorded": True, "value": False},
                "amdgpu_dpm": {"supported": True, "enabled": False},
            }))
            result = fixture.run("uninstall")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("systemctl unmask falcond.service", fixture.logged)
            self.assertNotIn("systemctl enable falcond.service", fixture.logged)
            self.assertNotIn("systemctl start falcond.service", fixture.logged)
            self.assertNotIn("gnome-extensions enable", fixture.logged)
            self.assertEqual(fixture.get_gsetting("power-saver-profile-on-low-battery"), "false")
            self.assertIn("powerprofilesctl configure-action amdgpu_dpm --disable", fixture.logged)
        finally:
            fixture.cleanup()

    def test_missing_recorded_items_fail_and_preserve_state(self):
        fixture = MigrationFixture()
        try:
            fixture.enable_falcond(False)
            (fixture.state / "falcond_missing").write_text("1")
            fixture.enable_auto_extension(False, False)
            import shutil
            shutil.rmtree(fixture.ext_dir)
            fixture.enable_ppd_action(supported=False)
            fixture.conflict_path.parent.mkdir(parents=True, exist_ok=True)
            fixture.conflict_path.write_text(json.dumps({
                "falcond": {"present": True, "enabled": True, "active": True},
                "auto_power_profile": {"present": True, "enabled": True},
                "gsd_low_battery": {"recorded": True, "value": True},
                "amdgpu_dpm": {"supported": True, "enabled": True},
            }))
            (fixture.state / "gsettings_fail_set").write_text("1")
            result = fixture.run("uninstall")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Warning: could not re-enable falcond", result.stdout)
            self.assertIn("no longer installed", result.stdout)
            self.assertIn("no longer supported", result.stdout)
            self.assertIn("could not set", result.stdout)
            self.assertTrue(fixture.conflict_path.exists())
        finally:
            fixture.cleanup()

    def test_failed_side_effect_restore_preserves_files_and_retries(self):
        self.write_active_side_effects()
        (self.fixture.backlight / "brightness").write_text("corrupt\n")
        result = self.fixture.run("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not restore brightness", result.stdout)
        self.assertTrue(self.fixture.config_path.exists())
        self.assertTrue(self.fixture.conflict_path.exists())
        self.assertTrue(self.fixture.runtime_path.exists())
        runtime = json.loads(self.fixture.runtime_path.read_text())
        self.assertIn("brightness", runtime)
        # Fix the backlight and retry; the remaining state is restored and cleaned.
        (self.fixture.backlight / "brightness").write_text("320000\n")
        retry = self.fixture.run("uninstall")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(
            (self.fixture.backlight / "brightness").read_text().strip(),
            "400000",
        )
        self.assertFalse(self.fixture.config_path.exists())
        self.assertFalse(self.fixture.conflict_path.exists())
        self.assertFalse(self.fixture.runtime_path.exists())

    def test_failed_conflict_restore_preserves_files_and_retries(self):
        (self.fixture.state / "gsettings_fail_set").write_text("1")
        result = self.fixture.run("uninstall")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not restore GSD", result.stdout)
        self.assertTrue(self.fixture.config_path.exists())
        self.assertTrue(self.fixture.conflict_path.exists())
        (self.fixture.state / "gsettings_fail_set").unlink()
        retry = self.fixture.run("uninstall")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertFalse(self.fixture.config_path.exists())
        self.assertFalse(self.fixture.conflict_path.exists())
        self.assertFalse(self.fixture.runtime_path.exists())

    def test_uninstall_refresh_restore_passes_desktop_uid(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tm2119_power.migration import ConflictMigration

        current = pwd.getpwuid(os.getuid())
        fixture = MigrationFixture()
        try:
            runtime = JsonStateStore(fixture.runtime_path)
            runtime.save({"refresh": {"active": False}})
            migration = ConflictMigration(
                desktop_user=current.pw_name,
                desktop_uid=current.pw_uid,
                auto_power_ext_dir=fixture.ext_dir,
                config_path=fixture.config_path,
                conflict_store=JsonStateStore(fixture.conflict_path),
                runtime_store=runtime,
            )
            captured = {}

            class CapturingGdctl:
                def __init__(self, command="gdctl", uid=None):
                    captured["uid"] = uid

                def run(self, args, timeout=10):
                    return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch.dict(
                os.environ,
                {"TM2119_XRAY_DROPIN_DIR": str(fixture.dropin_dir)},
            ), patch("tm2119_power.migration.GdctlRunner", CapturingGdctl):
                success, _messages = migration._restore_side_effects()
            self.assertTrue(success)
            self.assertEqual(captured["uid"], current.pw_uid)
        finally:
            fixture.cleanup()


if __name__ == "__main__":
    unittest.main()
