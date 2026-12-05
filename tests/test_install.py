import configparser
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    "tm2119-eco": "power",
    "tm2119-balanced": "balance_performance",
    "tm2119-balanced-battery": "balance_power",
    "tm2119-performance": "performance",
}


class TunedProfileTests(unittest.TestCase):
    def test_profiles_only_manage_governor_and_epp(self):
        for name, expected_epp in PROFILES.items():
            with self.subTest(profile=name):
                parser = configparser.ConfigParser()
                path = ROOT / "tuned" / "profiles" / name / "tuned.conf"
                self.assertEqual(parser.read(path), [str(path)])
                self.assertEqual(set(parser.sections()), {"main", "cpu"})
                self.assertEqual(parser["cpu"]["governor"], "powersave")
                self.assertEqual(parser["cpu"]["energy_performance_preference"], expected_epp)
                self.assertEqual(
                    set(parser["cpu"]), {"governor", "energy_performance_preference"}
                )
                self.assertNotIn("include", parser["main"])

    def test_ppd_maps_only_to_custom_profiles(self):
        parser = configparser.ConfigParser()
        self.assertEqual(parser.read(ROOT / "tuned/ppd.conf"), [str(ROOT / "tuned/ppd.conf")])
        self.assertEqual(
            dict(parser["profiles"]),
            {
                "power-saver": "tm2119-eco",
                "balanced": "tm2119-balanced",
                "performance": "tm2119-performance",
            },
        )
        self.assertEqual(parser["battery"]["balanced"], "tm2119-balanced-battery")
        self.assertFalse(parser["main"].getboolean("sysfs_acpi_monitor"))
        self.assertTrue(parser["main"].getboolean("battery_detection"))


class InstallerSafetyTests(unittest.TestCase):
    def test_installer_guards_boost_and_masks_autostart(self):
        install = (ROOT / "install.sh").read_text()
        self.assertIn("check_boost", install)
        self.assertIn("systemctl mask --runtime tuned.service tuned-ppd.service", install)
        self.assertLess(install.index("systemctl mask --runtime"), install.index("dnf install"))
        self.assertIn("tm2119-hotkeyd.service", install)
        self.assertIn("install-power-osd.sh", install)
        self.assertNotRegex(install, r">[^\n]*(?:cpufreq|boost)")

    def test_installer_preserves_the_current_desktop_profile(self):
        install = (ROOT / "install.sh").read_text()
        self.assertIn("powerprofilesctl get", install)
        self.assertIn('tuned-adm profile "$SELECTED_PROFILE"', install)
        self.assertIn('printf \'%s\\n\' "$SELECTED_PROFILE" > /etc/tuned/active_profile', install)
        self.assertNotIn("printf 'tm2119-balanced\\n' > /etc/tuned/active_profile", install)

    def test_installer_does_not_build_or_patch_legacy_components(self):
        install = (ROOT / "install.sh").read_text()
        for command in (
            "build-install-power-profiles-daemon",
            "build-install-radv-rembrandt",
            "iasl",
            "make -C",
            "modprobe acpi_call",
            "install_runtime_dependencies",
        ):
            self.assertNotIn(command, install)

    def test_osd_uses_current_shell_api_and_detects_stale_code(self):
        extension = (ROOT / "gnome-extension/xiaomi-power-osd@mhe10/extension.js").read_text()
        installer = (ROOT / "scripts/install-power-osd.sh").read_text()
        self.assertIn("osdWindowManager.showAll(icon, title, null)", extension)
        self.assertNotIn("showOne", extension)
        self.assertIn("expected_version", installer)
        self.assertIn("loaded_version", installer)
        self.assertIn("cached version", installer)

    def test_uninstaller_preserves_backups_and_safe_configuration(self):
        uninstall = (ROOT / "uninstall.sh").read_text()
        self.assertNotIn("rm -rf", uninstall)
        self.assertNotIn("tm2119-cu-fix", uninstall)
        self.assertNotIn("dnf install", uninstall)
        self.assertIn("Boost-neutral configuration and backups were retained", uninstall)

    def test_readme_has_prominent_boost_warning(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("NEVER enable CPU boost", readme)
        self.assertIn("fail to boot on battery", readme)
        self.assertIn("boost=1", readme)
        self.assertIn("no_turbo=0", readme)


if __name__ == "__main__":
    unittest.main()
