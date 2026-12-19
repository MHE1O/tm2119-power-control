import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "dmem-priority"


class DmemComponentSandboxTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.tmp = Path(self.temporary.name)
        self.root = self.tmp / "fakeroot"
        self.root.mkdir()
        self.systemctl = self.tmp / "systemctl"
        self.systemctl.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$*\" >> \"$DMEM_TEST_SYSTEMCTL_LOG\"\n"
            "exit 0\n"
        )
        self.systemctl.chmod(0o755)
        self.log = self.tmp / "systemctl.log"
        self.env = os.environ.copy()
        self.env.update({
            "DMEM_PRIORITY_ROOT": str(self.root),
            "DMEM_PRIORITY_SYSTEMCTL": str(self.systemctl),
            "DMEM_TEST_SYSTEMCTL_LOG": str(self.log),
        })

    def run_component(self, script, *args):
        return subprocess.run(
            ["bash", str(COMPONENT / script), *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def log_lines(self):
        if not self.log.exists():
            return []
        return self.log.read_text().splitlines()

    def test_install_copies_only_the_component_artifacts_with_fixed_modes(self):
        result = self.run_component("install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        daemon = self.root / "usr/local/sbin/dmem-priority"
        self_contained = self.root / "usr/local/lib/dmem-priority/optimizulina.py"
        unit = self.root / "etc/systemd/system/dmem-priority.service"
        conf = self.root / "etc/dmem-priority.conf"
        self.assertEqual(daemon.read_bytes(), (COMPONENT / "dmem-priority").read_bytes())
        self.assertEqual(
            self_contained.read_bytes(),
            (ROOT / "power/optimizulina.py").read_bytes(),
        )
        self.assertEqual(unit.read_bytes(), (COMPONENT / "dmem-priority.service").read_bytes())
        self.assertEqual(conf.read_bytes(), (COMPONENT / "dmem-priority.conf").read_bytes())
        self.assertEqual(stat.S_IMODE(daemon.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(self_contained.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(unit.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o644)
        files = {
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*") if path.is_file()
        }
        self.assertEqual(files, {
            "usr/local/sbin/dmem-priority",
            "usr/local/lib/dmem-priority/optimizulina.py",
            "etc/systemd/system/dmem-priority.service",
            "etc/dmem-priority.conf",
        })
        self.assertEqual(self.log_lines(), [
            "daemon-reload",
            "enable dmem-priority.service",
            "restart dmem-priority.service",
        ])
        output = result.stdout.lower()
        self.assertIn("reboot", output)
        self.assertIn("consent", output)

    def test_install_preserves_existing_config_and_updates_daemon_and_unit(self):
        conf = self.root / "etc/dmem-priority.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text("PROTECT_MIB=1024\n")
        result = self.run_component("install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(conf.read_text(), "PROTECT_MIB=1024\n")
        self.assertEqual(
            (self.root / "usr/local/sbin/dmem-priority").read_bytes(),
            (COMPONENT / "dmem-priority").read_bytes(),
        )
        self.assertEqual(
            (self.root / "usr/local/lib/dmem-priority/optimizulina.py").read_bytes(),
            (ROOT / "power/optimizulina.py").read_bytes(),
        )
        self.assertEqual(
            (self.root / "etc/systemd/system/dmem-priority.service").read_bytes(),
            (COMPONENT / "dmem-priority.service").read_bytes(),
        )
        self.assertIn("Preserving existing config", result.stdout)

    def test_uninstall_removes_only_the_three_artifacts_and_reloads_systemd(self):
        install = self.run_component("install.sh")
        self.assertEqual(install.returncode, 0, install.stderr)
        self.log.unlink()
        result = self.run_component("uninstall.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "usr/local/sbin/dmem-priority").exists())
        self.assertFalse((self.root / "usr/local/lib/dmem-priority/optimizulina.py").exists())
        self.assertFalse((self.root / "usr/local/lib/dmem-priority").exists())
        self.assertFalse((self.root / "etc/systemd/system/dmem-priority.service").exists())
        self.assertFalse((self.root / "etc/dmem-priority.conf").exists())
        self.assertEqual(
            [path for path in self.root.rglob("*") if path.is_file()], []
        )
        self.assertEqual(self.log_lines(), [
            "disable --now dmem-priority.service",
            "daemon-reload",
        ])
        output = result.stdout.lower()
        self.assertIn("reboot", output)
        self.assertIn("consent", output)

    def test_uninstall_tolerates_missing_service_and_is_idempotent(self):
        first = self.run_component("uninstall.sh")
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.run_component("uninstall.sh")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.log_lines(), [
            "disable --now dmem-priority.service",
            "daemon-reload",
            "disable --now dmem-priority.service",
            "daemon-reload",
        ])

    def test_component_scripts_do_not_reference_power_control_paths(self):
        for name in ("install.sh", "uninstall.sh"):
            text = (COMPONENT / name).read_text()
            for forbidden in (
                "/usr/local/bin/tm2119",
                "/etc/tm2119",
                "/usr/local/lib/tm2119",
                "tm2119-power-profile",
                "power-profiles-daemon",
            ):
                self.assertNotIn(forbidden, text, f"{name} references {forbidden}")

    def test_root_installers_and_scripts_never_reference_dmem(self):
        paths = [ROOT / "install.sh", ROOT / "uninstall.sh"]
        paths.extend(sorted((ROOT / "scripts").glob("*")))
        for path in paths:
            if not path.is_file():
                continue
            self.assertNotIn("dmem", path.read_text().lower(),
                             f"{path.relative_to(ROOT)} must not reference dmem")

    def test_snapshot_files_match_documented_provenance(self):
        readme = (COMPONENT / "README.md").read_text()
        daemon = COMPONENT / "dmem-priority"
        self.assertEqual(stat.S_IMODE(daemon.stat().st_mode), 0o755)
        for name in ("dmem-priority", "dmem-priority.service", "dmem-priority.conf"):
            digest = hashlib.sha256((COMPONENT / name).read_bytes()).hexdigest()
            self.assertIn(digest, readme, f"README missing SHA-256 for {name}")

    def test_component_scripts_are_valid_bash(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash not available")
        for name in ("install.sh", "uninstall.sh"):
            result = subprocess.run(
                [bash, "-n", str(COMPONENT / name)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
