import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.system import SystemBackend


class ServiceUnitTests(unittest.TestCase):
    def test_service_is_pulled_by_graphical_target_to_avoid_ppd_ordering_cycle(self):
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()

        self.assertIn("After=power-profiles-daemon.service", service)
        self.assertIn("WantedBy=graphical.target", service)
        self.assertNotIn("WantedBy=multi-user.target", service)

    def test_rembrandt_pixel_shader_cu_mask_fix_is_wired_in(self):
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()
        install = (ROOT / "install.sh").read_text()
        patch = (ROOT / "patches/mesa-rembrandt-empty-sa-ps-cu-mask.patch").read_text()

        self.assertIn("ExecStartPre=/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertIn("build-install-radv-rembrandt.sh", install)
        self.assertNotIn("tm2119-cu-fix restore", install)
        self.assertIn("cu_mask[se][sa]", patch)
        self.assertIn("return ~0u", patch)

    def test_ppd_patch_does_not_write_the_unsupported_boost_switch(self):
        patch = (ROOT / "patches/power-profiles-daemon-tm2119.patch").read_text()
        added = "\n".join(line for line in patch.splitlines() if line.startswith("+"))

        self.assertIn("firmware rejects both the global and per-policy boost", patch)
        self.assertNotIn("global_cpb_disabled", patch)
        self.assertNotIn("cpb", added)


class ApplyProfileTests(unittest.TestCase):
    def test_rejects_an_ec_that_did_not_accept_the_requested_profile(self):
        backend = SystemBackend()
        backend.ensure_acpi = lambda: None
        backend.acpi = lambda _expression: "0x01"

        with self.assertRaises(RuntimeError):
            backend.apply_profile("power-saver")

    def test_accepts_a_matching_ec_profile(self):
        backend = SystemBackend()
        backend.ensure_acpi = lambda: None
        backend.acpi = lambda _expression: "0x02"
        backend.get_dptc = lambda: 0
        backend.sync_epp = lambda _profile: None

        backend.apply_profile("power-saver")


class EppSyncTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.policy = Path(self.temporary.name) / "policy0"
        self.policy.mkdir()
        self.preference = self.policy / "energy_performance_preference"
        (self.policy / "energy_performance_available_preferences").write_text(
            "default performance balance_performance balance_power power\n"
        )
        self.backend = SystemBackend()

    def tearDown(self):
        self.temporary.cleanup()

    def sync(self, profile):
        with patch("tm2119_power.system.glob.glob", return_value=[str(self.policy)]):
            self.backend.sync_epp(profile)

    def test_preserves_ppd_battery_aware_balanced_preference(self):
        self.preference.write_text("balance_power\n")

        self.sync("balanced")

        self.assertEqual(self.preference.read_text().strip(), "balance_power")

    def test_moves_an_unrelated_preference_to_the_profile_value(self):
        self.preference.write_text("balance_power\n")

        self.sync("performance")

        self.assertEqual(self.preference.read_text().strip(), "performance")

    def test_power_saver_does_not_keep_a_performance_preference(self):
        self.preference.write_text("performance\n")

        self.sync("power-saver")

        self.assertEqual(self.preference.read_text().strip(), "power")


class InstallHygieneTests(unittest.TestCase):
    def test_ssdt_compiles_outside_the_tracked_tree(self):
        iasl = shutil.which("iasl")
        if not iasl:
            self.skipTest("iasl not available")
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "tm2119-runtime"
            subprocess.run(
                [iasl, "-ve", "-p", str(out), str(ROOT / "acpi/tm2119-runtime.dsl")],
                check=True, capture_output=True,
            )
            self.assertTrue(Path(str(out) + ".aml").is_file())
        self.assertFalse((ROOT / "acpi/tm2119-runtime.aml").exists())

    def test_staged_python_install_has_no_bytecode(self):
        with tempfile.TemporaryDirectory() as temporary:
            dest = Path(temporary) / "tm2119_power"
            subprocess.run(["install", "-d", str(dest)], check=True)
            sources = sorted((ROOT / "power/tm2119_power").glob("*.py"))
            subprocess.run(
                ["install", "-m", "0644", *[str(p) for p in sources], f"{dest}/"],
                check=True,
            )
            self.assertEqual(sorted(p.name for p in dest.iterdir()), [p.name for p in sources])
            self.assertEqual(list(dest.rglob("*.pyc")), [])
            self.assertEqual(list(dest.rglob("__pycache__")), [])


if __name__ == "__main__":
    unittest.main()
