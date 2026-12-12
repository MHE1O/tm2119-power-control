import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches" / "mesa-rembrandt-empty-sa-ps-cu-mask.patch"
SCRIPT = ROOT / "scripts" / "build-install-radv-rembrandt.sh"


class RadvPackageTests(unittest.TestCase):
    def test_patch_is_limited_to_the_tested_cu_mask_function(self):
        content = PATCH.read_text()
        self.assertEqual(content.count("--- a/"), 1)
        self.assertIn("--- a/src/amd/common/ac_gpu_info.c", content)
        self.assertIn("if (!info->cu_mask[se][sa])", content)
        self.assertIn("return ~0u;", content)
        self.assertIn("return BITFIELD_MASK(info->min_good_cu_per_sa);", content)
        for forbidden in ("PPSMC", "RSMU", "0x03B1", "cg_mask", "pg_mask"):
            self.assertNotIn(forbidden, content)

    def test_staging_applies_patch_and_installs_only_tm2119_assets(self):
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
        content = SCRIPT.read_text()
        self.assertIn("b9436b3e1a8be76fbd4823dc884f90596ab7c6ac5e1867a305e66ffccfb31a92", content)
        self.assertIn("-Dvulkan-drivers=amd", content)
        self.assertIn("-Dgallium-drivers=", content)
        self.assertIn("i686/libvulkan_radeon.so", content)
        self.assertIn("--cross-file", content)
        self.assertNotIn("/usr/lib64/libvulkan_radeon.so", content)

        (ROOT / ".build").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / ".build") as temporary:
            temp = Path(temporary)
            source_file = temp / "source/src/amd/common/ac_gpu_info.c"
            source_file.parent.mkdir(parents=True)
            source_file.write_text(
                "    * Disable the extra CUs for PS in other shader arrays to save power and thus\n"
                "    * increase clocks for busy CUs. In the future, we might disable or enable this\n"
                "    * tweak only for certain apps.\n"
                "    */\n"
                "   return BITFIELD_MASK(info->min_good_cu_per_sa);\n"
                "}\n"
            )
            driver = temp / "build/src/amd/vulkan/libvulkan_radeon.so"
            driver.parent.mkdir(parents=True)
            driver.write_text("test driver\n")
            driver_i686 = temp / "build-i686/src/amd/vulkan/libvulkan_radeon.so"
            driver_i686.parent.mkdir(parents=True)
            driver_i686.write_text("test 32-bit driver\n")
            pkgconfig_i686 = temp / "pkgconfig-i686"
            pkgconfig_i686.mkdir()
            generated_manifest = driver.parent / "radeon_devenv_icd.x86_64.json"
            generated_manifest.write_text(json.dumps({
                "ICD": {"api_version": "1.4.test", "library_path": str(driver)},
                "file_format_version": "1.0.1",
            }))
            fake_bin = temp / "bin"
            fake_bin.mkdir()
            for tool in ("meson", "ninja"):
                path = fake_bin / tool
                path.write_text("#!/bin/sh\nexit 0\n")
                path.chmod(0o755)
            stage = temp / "stage"
            env = os.environ.copy()
            env.update({
                "PATH": f"{fake_bin}:{env['PATH']}",
                "TM2119_MESA_SOURCE": str(temp / "source"),
                "TM2119_MESA_BUILD": str(temp / "build"),
                "TM2119_MESA_BUILD_I686": str(temp / "build-i686"),
                "TM2119_PKG_CONFIG_I686": str(pkgconfig_i686),
                "DESTDIR": str(stage),
            })
            result = subprocess.run([str(SCRIPT)], env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("return ~0u;", source_file.read_text())
            self.assertEqual(
                (stage / "usr/local/lib/tm2119-power/mesa/libvulkan_radeon.so").read_text(),
                "test driver\n",
            )
            self.assertEqual(
                (stage / "usr/local/lib/tm2119-power/mesa/i686/libvulkan_radeon.so").read_text(),
                "test 32-bit driver\n",
            )
            self.assertTrue((stage / "usr/local/bin/tm2119-cu-fix").is_file())
            self.assertFalse((stage / "etc/environment.d/90-tm2119-radv.conf").exists())
            self.assertFalse((stage / "etc/profile.d/tm2119-radv.sh").exists())
            self.assertFalse(
                (stage / "usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json").exists()
            )


    # --- cleanup-and-bugfixes 3.1-3.4: install/build hygiene ---

    def test_ssdt_is_compiled_into_build_dir_not_the_tracked_tree(self):
        install = (ROOT / "install.sh").read_text()
        self.assertIn('iasl -ve -p "$ROOT/.build/tm2119-runtime"', install)
        self.assertIn('"$ROOT/.build/tm2119-runtime.aml"', install)
        self.assertNotIn('"$ROOT/acpi/tm2119-runtime.aml"', install)
        self.assertFalse((ROOT / "acpi/tm2119-runtime.aml").exists())

    def test_install_copies_only_python_sources(self):
        install = (ROOT / "install.sh").read_text()
        self.assertNotIn("cp -a", install)
        self.assertIn('power/tm2119_power/*.py', install)

    def test_mesa_download_is_verified_temp_then_renamed(self):
        content = SCRIPT.read_text()
        self.assertIn("mktemp", content)
        self.assertIn("tar.xz.tmp", content)
        self.assertIn('mv "$tmp_archive" "$ARCHIVE"', content)
        self.assertIn("failed its SHA-256 check; replacing it", content)
        self.assertIn("Rerun this script to retry", content)

    def staging_run(self, temporary, args=(), env_extra=None, stale_i686=False):
        temp = Path(temporary)
        source_file = temp / "source/src/amd/common/ac_gpu_info.c"
        source_file.parent.mkdir(parents=True)
        source_file.write_text(
            "    * Disable the extra CUs for PS in other shader arrays to save power and thus\n"
            "    * increase clocks for busy CUs. In the future, we might disable or enable this\n"
            "    * tweak only for certain apps.\n"
            "    */\n"
            "   return BITFIELD_MASK(info->min_good_cu_per_sa);\n"
            "}\n"
        )
        driver = temp / "build/src/amd/vulkan/libvulkan_radeon.so"
        driver.parent.mkdir(parents=True)
        driver.write_text("test driver\n")
        driver_i686 = temp / "build-i686/src/amd/vulkan/libvulkan_radeon.so"
        driver_i686.parent.mkdir(parents=True)
        driver_i686.write_text("test 32-bit driver\n")
        fake_bin = temp / "bin"
        fake_bin.mkdir()
        for tool in ("meson", "ninja"):
            path = fake_bin / tool
            path.write_text("#!/bin/sh\nexit 0\n")
            path.chmod(0o755)
        stage = temp / "stage"
        pkgconfig_i686 = temp / "pkgconfig-i686"
        pkgconfig_i686.mkdir()
        stale = stage / "usr/local/lib/tm2119-power/mesa/i686/libvulkan_radeon.so"
        if stale_i686:
            stale.parent.mkdir(parents=True)
            stale.write_text("stale i686 payload\n")
        env = os.environ.copy()
        env.update({
            "PATH": f"{fake_bin}:{env['PATH']}",
            "TM2119_MESA_SOURCE": str(temp / "source"),
            "TM2119_MESA_BUILD": str(temp / "build"),
            "TM2119_MESA_BUILD_I686": str(temp / "build-i686"),
            "TM2119_PKG_CONFIG_I686": str(pkgconfig_i686),
            "DESTDIR": str(stage),
        })
        if env_extra:
            env.update(env_extra)
        if not (env_extra and "TM2119_BUILD_I686" in env_extra):
            env.pop("TM2119_BUILD_I686", None)
        result = subprocess.run([str(SCRIPT), *args], env=env, text=True, capture_output=True)
        return result, stage, stale

    def test_intentional_i686_skip_removes_stale_payload(self):
        for args, extra in ((("--no-i686",), None), ((), {"TM2119_BUILD_I686": "0"})):
            with self.subTest(args=args, extra=extra):
                with tempfile.TemporaryDirectory(dir=ROOT / ".build") as temporary:
                    result, _, stale = self.staging_run(
                        temporary, args=args, env_extra=extra, stale_i686=True
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("removing stale", (result.stdout + result.stderr).lower())
                    self.assertFalse(stale.exists())

    def test_attempted_i686_failure_keeps_payload_with_version_mismatch_warning(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".build") as temporary:
            result, _, stale = self.staging_run(
                temporary,
                env_extra={"TM2119_PKG_CONFIG_I686": str(Path(temporary) / "missing-pkgconfig")},
                stale_i686=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(stale.exists())
            self.assertEqual(stale.read_text(), "stale i686 payload\n")
            self.assertIn("version mismatch", (result.stdout + result.stderr).lower())
            self.assertIn("warning", result.stderr.lower())

    def sandbox_repo(self, temporary, curl_writes_valid):
        """Copy of the repo so the default-source download path can run in isolation."""
        temp = Path(temporary)
        repo = temp / "repo"
        shutil.copytree(
            ROOT, repo,
            ignore=shutil.ignore_patterns(".build", ".git", "__pycache__", "openspec", "*.pyc"),
        )
        content = (
            "    * Disable the extra CUs for PS in other shader arrays to save power and thus\n"
            "    * increase clocks for busy CUs. In the future, we might disable or enable this\n"
            "    * tweak only for certain apps.\n"
            "    */\n"
            "   return BITFIELD_MASK(info->min_good_cu_per_sa);\n"
            "}\n"
        ).encode()
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:xz") as archive_tar:
            info = tarfile.TarInfo("mesa-26.2.6/src/amd/common/ac_gpu_info.c")
            info.size = len(content)
            archive_tar.addfile(info, io.BytesIO(content))
        fake_tar = temp / "fake.tar.xz"
        fake_tar.write_bytes(buffer.getvalue())
        sha = hashlib.sha256(fake_tar.read_bytes()).hexdigest()
        payload = fake_tar
        if not curl_writes_valid:
            payload = temp / "garbage.tar.xz"
            payload.write_text("not the mesa archive")
        fake_bin = temp / "bin"
        fake_bin.mkdir()
        curl = fake_bin / "curl"
        curl.write_text(
            "#!/bin/sh\nout=''; prev=''\n"
            "for a in \"$@\"; do if [ \"$prev\" = '-o' ]; then out=\"$a\"; fi; prev=\"$a\"; done\n"
            f"cp '{payload}' \"$out\"\n"
        )
        curl.chmod(0o755)
        meson = fake_bin / "meson"
        meson.write_text("#!/bin/sh\nexit 0\n")
        meson.chmod(0o755)
        ninja = fake_bin / "ninja"
        ninja.write_text(
            "#!/bin/sh\ndir=''; prev=''\n"
            "for a in \"$@\"; do if [ \"$prev\" = '-C' ]; then dir=\"$a\"; fi; prev=\"$a\"; done\n"
            "mkdir -p \"$dir/src/amd/vulkan\"\n"
            "printf 'test driver\\n' > \"$dir/src/amd/vulkan/libvulkan_radeon.so\"\n"
        )
        ninja.chmod(0o755)
        archive = repo / ".build/mesa-26.2.6.tar.xz"
        archive.parent.mkdir()
        stage = temp / "stage"
        env = os.environ.copy()
        env.update({
            "PATH": f"{fake_bin}:{env['PATH']}",
            "TM2119_MESA_ARCHIVE_SHA256": sha,
            "TM2119_MESA_BUILD": str(temp / "build"),
            "DESTDIR": str(stage),
        })
        return repo, archive, env, stage, sha

    def test_corrupt_cached_mesa_archive_is_replaced(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".build") as temporary:
            repo, archive, env, stage, sha = self.sandbox_repo(temporary, True)
            archive.write_text("corrupt cached archive")
            result = subprocess.run(
                [str(repo / "scripts/build-install-radv-rembrandt.sh"), "--no-i686"],
                env=env, text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("replacing it", result.stderr)
            self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), sha)
            self.assertEqual(
                (stage / "usr/local/lib/tm2119-power/mesa/libvulkan_radeon.so").read_text(),
                "test driver\n",
            )

    def test_bad_mesa_download_is_deleted_and_fails_with_retry(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".build") as temporary:
            repo, archive, env, _, _ = self.sandbox_repo(temporary, False)
            result = subprocess.run(
                [str(repo / "scripts/build-install-radv-rembrandt.sh"), "--no-i686"],
                env=env, text=True, capture_output=True,
            )
            combined = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, combined)
            self.assertIn("retry", combined.lower())
            self.assertFalse(archive.exists())
            self.assertEqual(list((repo / ".build").glob(".mesa-*.tmp.*")), [])


if __name__ == "__main__":
    unittest.main()
