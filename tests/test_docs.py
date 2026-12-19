import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import PolicyConfig
from tm2119_power.status import format_policy_status


def normalized(text):
    return re.sub(r"\s+", " ", text)


class DocumentationConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.readme = (ROOT / "README.md").read_text()
        self.config_doc = (ROOT / "docs/user/configuration.md").read_text()
        self.usage_doc = (ROOT / "docs/user/usage.md").read_text()
        self.radv_doc = (ROOT / "docs/architecture/radv-cu-fix.md").read_text()
        docs = [ROOT / "README.md"]
        docs.extend(sorted((ROOT / "docs/user").glob("*.md")))
        docs.extend(sorted((ROOT / "docs/architecture").glob("*.md")))
        self.corpus = " ".join(normalized(path.read_text()) for path in docs)

    def test_documented_config_keys_and_defaults_match_loader(self):
        defaults = PolicyConfig().to_dict()
        for key, value in defaults.items():
            self.assertIn(f"`{key}`", self.config_doc,
                          f"docs/user/configuration.md missing config key {key}")
            row = next(
                (line for line in self.config_doc.splitlines()
                 if line.startswith(f"| `{key}` |")),
                None,
            )
            self.assertIsNotNone(row, f"config table missing row for {key}")
            if isinstance(value, bool):
                default_text = "true" if value else "false"
            elif isinstance(value, (list, tuple)):
                default_text = "empty" if not value else ", ".join(value)
            else:
                default_text = str(value)
            if default_text == "empty":
                self.assertIn("empty", row, row)
            else:
                self.assertIn(f"`{default_text}`", row, row)

    def test_docs_document_required_behavior_and_commands(self):
        required = (
            "org.tm2119.PowerPolicy",
            "SelectProfile",
            "GetPolicy",
            "SetPolicy",
            "GetStatus",
            "ShowWarning",
            "ShowProfile",
            "no desktop notifications",
            "notify-send",
            "app-gnome-steam-",
            "app-flatpak-com.valvesoftware.Steam-",
            "SteamLaunch AppId=",
            "SteamAppId",
            "SteamGameId",
            "X-Flatpak",
            "Inhibit(\"idle\")",
            "idle/screensaver",
            "gdctl",
            "2880x1800@60.001",
            "brightness_cap_enabled",
            "/sys/class/backlight",
            "046d:c52f",
            "05e3:0749",
            "343c:0000",
            "/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf",
            "OnUnitActiveSec=30s",
            "amdgpu_dpm",
            "amdgpu_panel_power",
            "falcond.service",
            "power-saver-profile-on-low-battery",
            "50-tm2119-power-policy.rules",
            "tm2119-power-profile status",
            "tm2119-power-profile set",
            "tm2119-power-profile cycle",
            "tm2119-power-profile osd",
            "automatic_policy",
            "weak-adapter-protection",
            "not migrated",
            "uninstall.sh",
            "Optimizulina",
            "game_disable_fractional_scaling",
            "GetFocusedWindowState",
            "xwayland-native-scaling",
            "org.gnome.mutter experimental-features",
            "EXTRA_GAME_GLOBS",
            "DETECT_WINE_PROTON",
            "PROTECT_MIB",
            "multi-monitor",
            "/usr/local/lib/dmem-priority/optimizulina.py",
            "Optimizulina: inactive",
            "Fullscreen scaling: inactive",
            "manual",
            "stale",
        )
        for needle in required:
            self.assertIn(needle, self.corpus, f"current docs missing {needle!r}")

    def test_radv_doc_documents_fixed_distribution_flow(self):
        radv_text = normalized(self.radv_doc)
        required = (
            "provision-fixed-radv.sh",
            "mesa-vulkan-drivers-git-freeworld",
            "mesa-vulkan-drivers-git",
            "min_good_cu_per_sa",
            "fixed-radv.manifest",
            "tm2119-cu-fix retire-legacy",
            "/etc/environment.d/90-tm2119-radv.conf",
            "/etc/profile.d/tm2119-radv.sh",
            "/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json",
            "no Mesa source build",
        )
        for needle in required:
            self.assertIn(needle, radv_text,
                          f"docs/architecture/radv-cu-fix.md missing {needle!r}")
        for forbidden in (
            "build-install-radv-rembrandt",
            "Mesa 26.2.6",
            "TM2119_MESA_",
        ):
            self.assertNotIn(forbidden, self.corpus,
                             f"current docs must not mention {forbidden!r}")

    def test_optimizulina_docs_document_classification_sensor_scaling_and_trial(self):
        optimizulina = normalized(
            (ROOT / "docs/architecture/optimizulina.md").read_text()
        )
        required = (
            "Unified Optimizulina game set",
            "Steam marker/fallback",
            "Flatpak Steam",
            "Wine/Proton",
            "ProtonFixes",
            "DSH",
            "performance_apps",
            "GetFocusedWindowState",
            "/proc/<pid>/cgroup",
            "wmctrl",
            "xprop",
            "never used",
            "0.5–1 s",
            "fullscreen scaling",
            "non-persistent",
            "manual user change",
            "overridden",
            "startup reconciliation",
            "dmem-priority",
            "xwayland-native-scaling",
            "rollback",
        )
        for needle in required:
            self.assertIn(needle, optimizulina,
                          f"docs/architecture/optimizulina.md missing {needle!r}")
        dmem_ops = normalized(
            (ROOT / "docs/operations/dmem-game-vram-priority.md").read_text()
        )
        for needle in (
            "shared Optimizulina detector",
            "protection from scopes leaving the game set",
            "reconciles stale",
            "EXTRA_GAME_GLOBS",
            "DETECT_WINE_PROTON",
            "PROTECT_MIB",
            "/usr/local/lib/dmem-priority/optimizulina.py",
            "ProtonFixes",
        ):
            self.assertIn(needle, dmem_ops,
                          f"dmem-game-vram-priority.md missing {needle!r}")

    def test_usage_status_sample_matches_formatter(self):
        sample_match = re.search(r"```text\n(GNOME ActiveProfile:.*?)```",
                                 self.usage_doc, re.S)
        self.assertIsNotNone(sample_match)
        line_text = sample_match.group(1).strip()
        sample_lines = line_text.splitlines()
        system = [line for line in sample_lines if line.startswith(
            ("GNOME ActiveProfile:", "EC STNM:", "DPTC:", "CPU EPP:")
        )]
        policy_lines = [line for line in sample_lines if line not in system]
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
                "game_scopes": [],
                "performance_apps_active": False,
                "performance_app_ids": [],
                "inhibition_active": False,
                "inhibition_enabled": True,
            },
            "optimizulina": {
                "active": False,
                "fullscreen": False,
                "game_scopes": [],
                "game_app_ids": [],
                "performance_apps_active": False,
                "scaling": {
                    "enabled": False,
                    "active": False,
                    "state": "inactive",
                    "error": None,
                },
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
                "brightness": {
                    "enabled": False,
                    "active": False,
                    "percent": 80,
                    "pending": False,
                },
                "usb": {
                    "enabled": True,
                    "active_devices": {"8-1.1": {"id": "046d:c52f"}},
                    "pending": False,
                },
                "xray": {
                    "enabled": True,
                    "active": True,
                    "interval_seconds": 30,
                    "pending": False,
                },
                "scaling": {
                    "enabled": False,
                    "active": False,
                    "state": "inactive",
                    "pending": False,
                    "error": None,
                },
                "amdgpu_dpm": {
                    "supported": True,
                    "toggle_enabled": True,
                    "automatic_policy": True,
                    "current_enabled": True,
                    "prior_enabled": False,
                },
            },
        }
        self.assertEqual(policy_lines, format_policy_status(snapshot))


if __name__ == "__main__":
    unittest.main()
