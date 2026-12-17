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

FIXED_GPU = AFFECTED_GPU.replace("min_good_cu_per_sa = 2", "min_good_cu_per_sa = 6")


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


    def sha256_file(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def fixed_env_paths(self, temporary):
        root = Path(temporary)
        override_dir = root / "overrides"
        overrides = [
            override_dir / "90-tm2119-radv.conf",
            override_dir / "tm2119-radv.sh",
            override_dir / "tm2119_radeon_icd.x86_64.json",
        ]
        return {
            "TM2119_RADV_PATCHED_DIR": str(root / "mesa"),
            "TM2119_RADV_BACKUP_DIR": str(root / "backup"),
            "TM2119_RADV_OVERRIDE_FILES": ":".join(str(p) for p in overrides),
            "TM2119_RADV_FIXED_MANIFEST": str(root / "state/fixed-radv.manifest"),
        }, overrides

    def fixed_fixture(self, temporary, gpu_info=FIXED_GPU):
        driver, patched, backup, env = self.fixture(temporary, gpu_info)
        paths, overrides = self.fixed_env_paths(temporary)
        env.update(paths)
        env["TM2119_RADV_PATCHED_DIR"] = str(patched.parent)
        env["TM2119_RADV_BACKUP_DIR"] = str(backup.parent)
        return driver, patched, backup, env, overrides

    def rewrite_vulkaninfo(self, temporary, gpu_info):
        vulkaninfo = Path(temporary) / "bin/vulkaninfo"
        vulkaninfo.write_text(
            f"#!/bin/sh\n[ \"${{RADV_DEBUG:-}}\" = info ] || exit 0\ncat >&2 <<'EOF'\n{gpu_info}EOF\n"
        )
        vulkaninfo.chmod(0o755)

    def multi_fixed_fixture(self, temporary, gpu_info=FIXED_GPU):
        driver64, driver32, patched64, patched32, env = self.multi_fixture(temporary)
        self.rewrite_vulkaninfo(temporary, gpu_info)
        paths, overrides = self.fixed_env_paths(temporary)
        env.update(paths)
        return driver64, driver32, patched64, patched32, env, overrides

    def write_fixed_manifest(self, env, entries):
        manifest = Path(env["TM2119_RADV_FIXED_MANIFEST"])
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            "".join(f"{path}\t{digest}\n" for path, digest in entries.items())
        )
        return manifest

    def test_check_upstream_fixed_driver_is_healthy_without_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, _, env, _ = self.fixed_fixture(temporary)
            patched.unlink()
            result = self.run_script("check", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("upstream-fixed", result.stdout)
            self.assertNotIn("missing payload", result.stdout + result.stderr)

    def test_fix_upstream_fixed_driver_is_noop_success_without_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, _, env, _ = self.fixed_fixture(temporary)
            patched.unlink()
            result = self.run_script("fix", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(driver.read_text(), "stock driver\n")
            self.assertIn("upstream-fixed", result.stdout)

    def test_fix_upstream_fixed_retires_legacy_artifacts_and_overrides(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env, overrides = self.fixed_fixture(temporary)
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text("pre-fix stock\n")
            legacy_manifest = self.manifest_for(backup)
            legacy_manifest.write_text(f"{driver}\t{'0' * 64}\n")
            for override in overrides:
                override.parent.mkdir(parents=True, exist_ok=True)
                override.write_text("legacy override\n")

            result = self.run_script("fix", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(driver.read_text(), "stock driver\n")
            self.assertFalse(patched.parent.exists())
            self.assertFalse(backup.parent.exists())
            for override in overrides:
                self.assertFalse(override.exists(), override)

    def test_retire_legacy_defers_when_any_architecture_is_not_fixed(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, patched64, patched32, env, _ = self.multi_fixed_fixture(temporary)
            # Make the 32-bit driver legacy-patched; 64-bit is dynamically fixed.
            driver32.write_bytes(patched32.read_bytes())
            backup_dir = Path(env["TM2119_RADV_BACKUP_DIR"])
            backup_dir.mkdir(parents=True, exist_ok=True)
            (backup_dir / "libvulkan_radeon.so.stock").write_text("pre-fix backup\n")

            result = self.run_script("retire-legacy", env)
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn(str(driver32), combined)
            self.assertTrue(patched64.exists(), "legacy payload must be retained")
            self.assertTrue((backup_dir / "libvulkan_radeon.so.stock").exists(),
                            "legacy recovery backup must be retained")

    def test_retire_legacy_failure_preserves_recovery_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, patched, backup, env, overrides = self.fixed_fixture(temporary)
            backup.write_text("pre-fix stock\n")
            # A directory at an override path must fail removal without
            # deleting the payload or pre-fix backup.
            overrides[0].mkdir(parents=True, exist_ok=True)
            result = self.run_script("retire-legacy", env)
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("not a regular file", combined)
            self.assertEqual(driver.read_text(), "stock driver\n")
            self.assertTrue(patched.exists())
            self.assertTrue(backup.exists())

    def test_check_mixed_fixed_64_and_unfixed_32_is_unhealthy(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, _, patched32, env, _ = self.multi_fixed_fixture(
                temporary
            )
            patched32.unlink()
            result = self.run_script("check", env)
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1, combined)
            self.assertIn(f"Healthy: upstream-fixed RADV is installed at {driver64}", result.stdout)
            self.assertIn(str(driver32), result.stdout)
            self.assertIn("missing payload", result.stdout)

    def test_check_mixed_fixed_64_and_legacy_32_is_healthy(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, _, patched32, env, _ = self.multi_fixed_fixture(
                temporary
            )
            driver32.write_bytes(patched32.read_bytes())
            result = self.run_script("check", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_check_mixed_legacy_64_and_recorded_fixed_32_is_healthy(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, patched64, _, env = self.multi_fixture(temporary)
            env.update(self.fixed_env_paths(temporary)[0])
            driver64.write_bytes(patched64.read_bytes())
            fixed32 = driver32.read_bytes()
            self.write_fixed_manifest(env, {str(driver32): self.sha256_file(driver32)})
            result = self.run_script("check", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"Healthy: patched RADV is installed at {driver64}", result.stdout)
            self.assertIn(f"Healthy: upstream-fixed RADV is installed at {driver32}", result.stdout)

    def test_fix_mixed_64_fixed_and_unfixed_32_fails_until_all_paths_fixed(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, _, patched32, env, _ = self.multi_fixed_fixture(
                temporary
            )
            patched32.unlink()
            result = self.run_script("fix", env)
            combined = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1, combined)
            self.assertIn(str(driver32), combined)
            self.assertIn("missing payload", combined)
            self.assertNotEqual(driver32.read_text(), "")

    def test_restore_leaves_upstream_fixed_driver_untouched_even_with_old_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver, _, backup, env, _ = self.fixed_fixture(temporary)
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text("old pre-fix stock\n")
            result = self.run_script("restore", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("no rollback needed", result.stdout)
            self.assertEqual(driver.read_text(), "stock driver\n")

    def test_restore_handles_mixed_architectures_independently(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, patched64, _, env = self.multi_fixture(temporary)
            env.update(self.fixed_env_paths(temporary)[0])
            backup_dir = Path(env["TM2119_RADV_BACKUP_DIR"])
            backup_dir.mkdir(parents=True, exist_ok=True)
            stock64 = driver64.read_bytes()
            (backup_dir / "libvulkan_radeon.so.stock").write_bytes(stock64)
            driver64.write_bytes(patched64.read_bytes())
            # Mark the i686 driver as verified upstream-fixed via recorded hash.
            fixed32_bytes = driver32.read_bytes()
            self.write_fixed_manifest(env, {str(driver32): self.sha256_file(driver32)})
            (backup_dir / "libvulkan_radeon.so.stock.i686").write_text("old pre-fix 32 stock\n")

            result = self.run_script("restore", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(driver64.read_bytes(), stock64)
            self.assertEqual(driver32.read_bytes(), fixed32_bytes)

    def test_recorded_fixed_manifest_allows_i686_path_without_dynamic_probe(self):
        with tempfile.TemporaryDirectory() as temporary:
            driver64, driver32, patched64, patched32, env, _ = self.multi_fixed_fixture(
                temporary
            )
            driver32.write_bytes(b"verified fixed i686\n")
            self.write_fixed_manifest(env, {str(driver32): self.sha256_file(driver32)})
            patched32.unlink()
            result = self.run_script("check", env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"Healthy: upstream-fixed RADV is installed at {driver64}", result.stdout)
            self.assertIn(f"Healthy: upstream-fixed RADV is installed at {driver32}", result.stdout)


if __name__ == "__main__":
    unittest.main()
