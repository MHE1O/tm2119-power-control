import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "tm2119-cu-fix.sh"

AFFECTED_GPU = """GPU0:
    vendorID = 0x1002
    deviceID = 0x1681
Shader core info:
    cu_mask[SE0][SA0] = 0x3f (6) CU_EN = 0x3f
    cu_mask[SE0][SA1] = 0x0 (0) CU_EN = 0x0
    min_good_cu_per_sa = 2
    max_sa_per_se = 2
"""


class CuFixTests(unittest.TestCase):
    def fixture(self, temporary, gpu_info=AFFECTED_GPU):
        root = Path(temporary)
        driver = root / "usr/lib64/libvulkan_radeon.so"
        patched = root / "patched/libvulkan_radeon.so"
        backup = root / "backup/libvulkan_radeon.so.stock"
        driver.parent.mkdir(parents=True)
        patched.parent.mkdir(parents=True)
        backup.parent.mkdir(parents=True)
        driver.write_text("stock driver\n")
        patched.write_text("patched driver\n")
        vulkaninfo = root / "bin/vulkaninfo"
        vulkaninfo.parent.mkdir()
        vulkaninfo.write_text(
            f"#!/bin/sh\n[ \"${{RADV_DEBUG:-}}\" = info ] || exit 0\ncat >&2 <<'EOF'\n{gpu_info}EOF\n"
        )
        vulkaninfo.chmod(0o755)
        env = os.environ.copy()
        env.update({
            "TM2119_RADV_DRIVER": str(driver),
            "TM2119_RADV_PATCHED": str(patched),
            "TM2119_RADV_BACKUP": str(backup),
            "TM2119_VULKANINFO": str(vulkaninfo),
        })
        return driver, patched, backup, env

    def test_check_reports_affected_stock_driver_as_unhealthy(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, _, _, env = self.fixture(temporary)
            result = subprocess.run(
                ["bash", str(SCRIPT), "check"], env=env, text=True, capture_output=True
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("empty SA1", result.stdout)

    def test_fix_backs_up_stock_and_installs_patched_driver(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            result = subprocess.run(
                ["bash", str(SCRIPT), "fix"], env=env, text=True, capture_output=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(driver.read_bytes(), patched.read_bytes())
            self.assertEqual(backup.read_text(), "stock driver\n")
            check = subprocess.run(
                ["bash", str(SCRIPT), "check"], env=env, text=True, capture_output=True
            )
            self.assertEqual(check.returncode, 0, check.stderr)

    def test_fix_rejects_unverified_distribution_update_without_overwriting_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, _, backup, env = self.fixture(temporary)
            subprocess.run(["bash", str(SCRIPT), "fix"], env=env, check=True, capture_output=True)
            driver.write_text("updated stock driver\n")

            result = subprocess.run(
                ["bash", str(SCRIPT), "fix"], env=env, text=True, capture_output=True
            )
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("unverifiable", combined)
            self.assertEqual(backup.read_text(), "stock driver\n")
            self.assertEqual(driver.read_text(), "updated stock driver\n")

    def run_script(self, command, env):
        return subprocess.run(
            ["bash", str(SCRIPT), command], env=env, text=True, capture_output=True
        )

    def manifest_for(self, backup):
        return backup.parent / "tm2119-cu-fix.manifest"

    def manifest_entries(self, backup):
        manifest = self.manifest_for(backup)
        if not manifest.exists():
            return {}
        entries = {}
        for line in manifest.read_text().splitlines():
            if not line:
                continue
            path, digest = line.split("\t", 1)
            entries[path] = digest
        return entries

    def multi_fixture(self, temporary, with_i686_payload=True):
        """64-bit (ELF) + 32-bit drivers discovered via the scan-path override."""
        bash = shutil.which("bash")
        true = shutil.which("true")
        if not bash or not true:
            self.skipTest("ELF binaries needed to classify the 64-bit fixture driver")
        root = Path(temporary)
        driver64 = root / "lib64/libvulkan_radeon.so"
        driver32 = root / "lib32/libvulkan_radeon.so"
        driver64.parent.mkdir(parents=True)
        driver32.parent.mkdir(parents=True)
        shutil.copy(bash, driver64)
        driver32.write_text("stock 32-bit driver\n")
        patched_dir = root / "mesa"
        patched64 = patched_dir / "libvulkan_radeon.so"
        patched64.parent.mkdir(parents=True)
        shutil.copy(true, patched64)
        if patched64.read_bytes() == driver64.read_bytes():
            self.skipTest("fixture ELF binaries happen to be identical")
        patched32 = patched_dir / "i686/libvulkan_radeon.so"
        if with_i686_payload:
            patched32.parent.mkdir(parents=True)
            patched32.write_text("patched 32-bit driver\n")
        vulkaninfo = root / "bin/vulkaninfo"
        vulkaninfo.parent.mkdir()
        vulkaninfo.write_text(
            f"#!/bin/sh\n[ \"${{RADV_DEBUG:-}}\" = info ] || exit 0\ncat >&2 <<'EOF'\n{AFFECTED_GPU}EOF\n"
        )
        vulkaninfo.chmod(0o755)
        env = os.environ.copy()
        env.pop("TM2119_RADV_DRIVER", None)
        env.pop("TM2119_RADV_PATCHED", None)
        env.pop("TM2119_RADV_BACKUP", None)
        env.update({
            "TM2119_RADV_DRIVER_PATHS": f"{driver64}:{driver32}",
            "TM2119_RADV_PATCHED_DIR": str(patched_dir),
            "TM2119_RADV_BACKUP_DIR": str(root / "backup"),
            "TM2119_VULKANINFO": str(vulkaninfo),
        })
        return driver64, driver32, patched64, patched32, env

    def test_fix_patches_available_driver_but_exits_nonzero_when_i686_payload_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, patched64, patched32, env = self.multi_fixture(
                temporary, with_i686_payload=False
            )
            result = self.run_script("fix", env)
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1, combined)
            self.assertIn(str(patched32), combined)
            self.assertIn("missing payload", combined)
            self.assertEqual(driver64.read_bytes(), patched64.read_bytes())
            self.assertEqual(driver32.read_text(), "stock 32-bit driver\n")

    def test_check_reports_status_of_every_driver(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, _, _, env = self.multi_fixture(
                temporary, with_i686_payload=False
            )
            self.run_script("fix", env)
            result = self.run_script("check", env)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(f"Healthy: patched RADV is installed at {driver64}", result.stdout)
            self.assertIn(str(driver32), result.stdout)
            self.assertIn("missing payload", result.stdout)

    def test_fix_missing_payload_single_driver_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, _, env = self.fixture(temporary)
            patched.unlink()
            result = self.run_script("fix", env)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(str(patched), result.stdout + result.stderr)
            self.assertEqual(driver.read_text(), "stock driver\n")

    def test_fix_unaffected_topology_is_noop_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, _, _, env = self.fixture(temporary, gpu_info="")
            result = self.run_script("fix", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(driver.read_text(), "stock driver\n")

    def test_restore_stock_already_in_place_even_when_payload_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            backup.write_text("stock driver\n")
            patched.unlink()
            result = self.run_script("restore", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("already in place", result.stdout)
            self.assertEqual(driver.read_text(), "stock driver\n")

    def test_restore_rolls_back_patched_driver_by_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            backup.write_text("stock driver\n")
            driver.write_text("patched driver\n")
            result = self.run_script("restore", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(driver.read_bytes(), backup.read_bytes())

    def test_restore_missing_payload_cannot_verify_stock(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            backup.write_text("stock driver\n")
            driver.write_text("unknown driver\n")
            patched.unlink()
            result = self.run_script("restore", env)
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("cannot be verified", combined)
            self.assertIn("patched payload missing", combined)
            self.assertEqual(driver.read_text(), "unknown driver\n")

    def test_restore_patched_driver_without_backup_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, _, _, env = self.fixture(temporary)
            driver.write_text("patched driver\n")
            result = self.run_script("restore", env)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("backup not found", (result.stdout + result.stderr).lower())

    def test_nonexistent_configured_driver_is_not_found_in_all_commands(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, _, _, env = self.fixture(temporary)
            env["TM2119_RADV_DRIVER"] = str(Path(temporary) / "missing/libvulkan_radeon.so")
            for command in ("check", "fix", "restore"):
                with self.subTest(command=command):
                    result = self.run_script(command, env)
                    combined = result.stdout + result.stderr
                    self.assertNotEqual(result.returncode, 0, combined)
                    self.assertIn("not found", combined.lower())
                    if command == "check":
                        self.assertNotIn("missing payload", combined.lower())

    def test_service_repairs_updates_and_uninstall_restores_stock(self):
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()
        uninstall = (ROOT / "uninstall.sh").read_text()
        self.assertIn("ExecStartPre=/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertIn("/usr/local/bin/tm2119-cu-fix restore", uninstall)

    def test_fix_payload_upgrade_preserves_stock_backup_and_updates_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            first = self.run_script("fix", env)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            old_hash = hashlib.sha256(patched.read_bytes()).hexdigest()
            self.assertEqual(self.manifest_entries(backup), {str(driver): old_hash})

            patched.write_text("upgraded patched driver\n")
            new_hash = hashlib.sha256(patched.read_bytes()).hexdigest()
            self.assertNotEqual(new_hash, old_hash)
            second = self.run_script("fix", env)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(backup.read_text(), "stock driver\n")
            self.assertEqual(driver.read_bytes(), patched.read_bytes())
            self.assertEqual(self.manifest_entries(backup), {str(driver): new_hash})

    def test_fix_unknown_driver_state_leaves_backup_and_driver_untouched(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, _, backup, env = self.fixture(temporary)
            backup.write_text("stock backup\n")
            driver.write_text("unknown driver\n")
            manifest = self.manifest_for(backup)
            original_manifest = f"{driver}\t{'0' * 64}\n"
            manifest.write_text(original_manifest)

            result = self.run_script("fix", env)
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("unverifiable", combined)
            self.assertEqual(backup.read_text(), "stock backup\n")
            self.assertEqual(driver.read_text(), "unknown driver\n")
            self.assertEqual(manifest.read_text(), original_manifest)

    def test_restore_rolls_back_current_patched_driver_with_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            fixed = self.run_script("fix", env)
            self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
            self.assertEqual(driver.read_bytes(), patched.read_bytes())

            result = self.run_script("restore", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(driver.read_text(), "stock driver\n")
            self.assertEqual(backup.read_text(), "stock driver\n")

    def test_restore_rolls_back_older_recorded_patched_driver(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            fixed = self.run_script("fix", env)
            self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
            patched.write_text("newer patched driver\n")
            self.assertNotEqual(driver.read_bytes(), patched.read_bytes())

            result = self.run_script("restore", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(driver.read_text(), "stock driver\n")
            self.assertEqual(backup.read_text(), "stock driver\n")

    def test_restore_missing_payload_with_recorded_patched_driver_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env = self.fixture(temporary)
            fixed = self.run_script("fix", env)
            self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
            patched.unlink()

            result = self.run_script("restore", env)
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("cannot be verified", combined)
            self.assertIn("patched payload missing", combined)
            self.assertEqual(driver.read_text(), "patched driver\n")
            self.assertEqual(backup.read_text(), "stock driver\n")

    def test_restore_unknown_driver_hash_fails_without_claiming_stock(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, _, backup, env = self.fixture(temporary)
            backup.write_text("stock backup\n")
            driver.write_text("unknown driver\n")
            manifest = self.manifest_for(backup)
            manifest.write_text(f"{driver}\t{'1' * 64}\n")

            result = self.run_script("restore", env)
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("unverifiable", combined)
            self.assertIn("cannot be verified", combined)
            self.assertNotIn("already in place", result.stdout)
            self.assertEqual(driver.read_text(), "unknown driver\n")
            self.assertEqual(backup.read_text(), "stock backup\n")

    def test_service_start_surfaces_missing_payload_failure(self):
        # Spec scenario "missing payload blocks service start loudly": the
        # unit's ExecStartPre must be strict (no '-' ignore-failure prefix)
        # and `fix` must exit non-zero naming the missing payload.
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()
        self.assertIn("ExecStartPre=/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertNotIn("ExecStartPre=-", service)
        with tempfile.TemporaryDirectory() as temporary:
            _, patched, _, env = self.fixture(temporary)
            patched.unlink()
            result = self.run_script("fix", env)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(str(patched), result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
