import os
import shutil
import socket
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


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o755)


class ShellHelperTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        _write_executable(self.bin / "id", "#!/bin/sh\nexit 0\n")
        _write_executable(self.bin / "logname", "#!/bin/sh\nexit 1\n")

    def tearDown(self):
        self.temporary.cleanup()

    def test_resolves_recorded_desktop_user_and_falls_back(self):
        recorded = self.root / "desktop-user"
        env = {**os.environ, "PATH": str(self.bin)}

        def resolve(sudo_user, content=None):
            if content is None:
                recorded.unlink(missing_ok=True)
            else:
                recorded.write_text(content + "\n")
            return subprocess.run(
                [
                    "/bin/bash", "-c",
                    'set -euo pipefail; source "$1"; resolve_desktop_user "$2"',
                    "bash", str(ROOT / "scripts/common.sh"), str(recorded),
                ],
                env={**env, "SUDO_USER": sudo_user},
                capture_output=True, text=True,
            )

        with self.subTest("empty sudo user uses recorded user"):
            result = resolve("", "recorded-user")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "recorded-user")

        with self.subTest("different sudo user still prefers recorded user"):
            result = resolve("different-user", "recorded-user")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "recorded-user")

        with self.subTest("missing record falls back to desktop_user"):
            result = resolve("different-user", None)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "different-user")

        with self.subTest("invalid root record falls back"):
            result = resolve("different-user", "root")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "different-user")

    def test_records_multiple_acpi_modules_and_reads_legacy_format(self):
        state = self.root / "state"
        state.mkdir()
        legacy = "/lib/modules/6.1/extra/acpi_call.ko"
        first = "/lib/modules/6.2/extra/acpi_call.ko"
        second = "/lib/modules/6.3/extra/acpi_call.ko"
        (state / "acpi-call-module").write_text(legacy + "\n")
        result = subprocess.run(
            [
                "/bin/bash", "-c",
                'set -euo pipefail; source "$1"; '
                'record_acpi_module "$2" "$3"; '
                'record_acpi_module "$2" "$4"; '
                'record_acpi_module "$2" "$3"; '
                'read_acpi_modules "$2"',
                "bash", str(ROOT / "scripts/common.sh"),
                str(state), first, second,
            ],
            env={**os.environ, "PATH": "/usr/bin:/bin"},
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(), sorted([legacy, first, second])
        )
        self.assertFalse((state / "acpi-call-module").exists())
        self.assertEqual(
            (state / "acpi-call-modules").read_text().splitlines(),
            sorted([legacy, first, second]),
        )

        legacy_only = self.root / "legacy-state"
        legacy_only.mkdir()
        (legacy_only / "acpi-call-module").write_text(legacy + "\n")
        legacy_result = subprocess.run(
            [
                "/bin/bash", "-c",
                'set -euo pipefail; source "$1"; read_acpi_modules "$2"',
                "bash", str(ROOT / "scripts/common.sh"), str(legacy_only),
            ],
            env={**os.environ, "PATH": "/usr/bin:/bin"},
            capture_output=True, text=True,
        )
        self.assertEqual(legacy_result.returncode, 0, legacy_result.stderr)
        self.assertEqual(legacy_result.stdout.splitlines(), [legacy])


class AcpiInstallWiringTests(unittest.TestCase):
    def test_install_preserves_and_records_fallback_acpi_module(self):
        install = (ROOT / "install.sh").read_text()
        self.assertNotIn("rm -f /usr/local/lib/tm2119-power/acpi_call.ko", install)
        self.assertIn(
            "FALLBACK_ACPI_KO=/usr/local/lib/tm2119-power/acpi_call.ko", install
        )
        self.assertIn('record_acpi_module "$STATE_DIR"', install)
        self.assertIn('if [ ! -f "$FALLBACK_ACPI_KO" ]', install)

    def test_uninstall_removes_all_modules_and_aml_before_table_rmdir(self):
        uninstall = (ROOT / "uninstall.sh").read_text()
        self.assertIn('read_acpi_modules "$STATE_DIR"', uninstall)
        self.assertLess(
            uninstall.index("/sys/kernel/config/acpi/table/tm2119/aml"),
            uninstall.index("rmdir /sys/kernel/config/acpi/table/tm2119"),
        )


class OsdInstallScriptTests(unittest.TestCase):
    def test_enable_failure_warns_and_continues(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fake_bin = root / "bin"
            log = root / "commands.log"
            _write_executable(fake_bin / "id", "#!/bin/sh\necho 1000\n")
            _write_executable(
                fake_bin / "gnome-extensions",
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{log}"\n'
                'if [ "$1" = enable ]; then exit 1; fi\n'
                "exit 0\n",
            )
            _write_executable(
                fake_bin / "gdbus",
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{log}"\n'
                "exit 1\n",
            )
            _write_executable(fake_bin / "sleep", "#!/bin/sh\nexit 0\n")
            runtime = root / "runtime"
            runtime.mkdir()
            bus = runtime / "bus"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(bus))
            server.listen(1)
            try:
                home = root / "home"
                home.mkdir()
                result = subprocess.run(
                    [
                        "/bin/bash", str(ROOT / "scripts/install-power-osd.sh"),
                    ],
                    env={
                        **os.environ,
                        "PATH": f"{fake_bin}:/usr/bin:/bin",
                        "HOME": str(home),
                        "XDG_RUNTIME_DIR": str(runtime),
                        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus}",
                    },
                    capture_output=True, text=True,
                )
            finally:
                server.close()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Warning:", result.stderr)
            self.assertIn("log out and back in", result.stdout.lower())
            extension = (
                home / ".local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10"
            )
            self.assertTrue((extension / "extension.js").is_file())
            self.assertIn("enable xiaomi-power-osd@mhe10", log.read_text())


class UninstallScriptHarness(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sysroot = self.root / "sysroot"
        self.bin = self.root / "bin"
        self.bin.mkdir(parents=True)
        self.command_log = self.root / "commands.log"
        self.migration_log = self.root / "migration.log"
        self.runuser_log = self.root / "runuser.log"
        self.depmod_log = self.root / "depmod.log"
        self.desktop_home = self.sysroot / "home/deskuser"
        self.other_home = self.sysroot / "home/otheruser"
        self.state_dir = self.sysroot / "var/lib/tm2119-power"
        self.policy_dir = self.sysroot / "etc/tm2119-power"
        self.helper = self.sysroot / "usr/local/bin/tm2119-cu-fix"
        self.payload_dir = self.sysroot / "usr/local/lib/tm2119-power/mesa"
        self.fallback = self.sysroot / "usr/local/lib/tm2119-power/acpi_call.ko"
        self._write_fakes()
        self.repo = self.root / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts/common.sh", self.repo / "scripts/common.sh")
        script = (ROOT / "uninstall.sh").read_text()
        replacements = (
            ("/var/lib/tm2119-power", str(self.state_dir)),
            ("/etc/", f"{self.sysroot / 'etc'}/"),
            ("/usr/local/", f"{self.sysroot / 'usr/local'}/"),
            ("/usr/share/", f"{self.sysroot / 'usr/share'}/"),
            ("/run/tm2119-power", str(self.sysroot / "run/tm2119-power")),
            ("/sys/kernel/config", str(self.sysroot / "sys/kernel/config")),
            ("/lib/modules/", f"{self.sysroot / 'lib/modules'}/"),
            ("/usr/bin/python3", str(self.bin / "fake-python3")),
        )
        for old, new in replacements:
            script = script.replace(old, new)
        (self.repo / "uninstall.sh").write_text(script)

    def tearDown(self):
        self.temporary.cleanup()

    def _write_fakes(self):
        _write_executable(
            self.bin / "id",
            "#!/bin/sh\n"
            'if [ "$1" = "-u" ]; then\n'
            '    if [ -n "${2:-}" ]; then echo 1000; else echo 0; fi\n'
            "    exit 0\n"
            "fi\n"
            "exit 0\n",
        )
        _write_executable(self.bin / "logname", "#!/bin/sh\nexit 1\n")
        _write_executable(
            self.bin / "getent",
            "#!/bin/sh\n"
            'if [ "$1" = "passwd" ]; then\n'
            '    case "$2" in\n'
            f'        deskuser) echo "deskuser:x:1000:1000::{self.desktop_home}:/bin/bash"; exit 0 ;;\n'
            f'        otheruser) echo "otheruser:x:1001:1001::{self.other_home}:/bin/bash"; exit 0 ;;\n'
            "    esac\n"
            "fi\n"
            "exit 2\n",
        )
        _write_executable(
            self.bin / "systemctl",
            "#!/bin/sh\n"
            f'printf "systemctl %s\\n" "$*" >> "{self.command_log}"\n'
            "exit 0\n",
        )
        _write_executable(
            self.bin / "depmod",
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{self.depmod_log}"\n'
            "exit 0\n",
        )
        _write_executable(
            self.bin / "runuser",
            "#!/bin/sh\n"
            f'printf "runuser %s\\n" "$*" >> "{self.runuser_log}"\n'
            "exit 0\n",
        )
        _write_executable(
            self.bin / "gnome-extensions",
            "#!/bin/sh\nexit 0\n",
        )
        _write_executable(
            self.bin / "fake-python3",
            "#!/bin/sh\n"
            f'printf "%s\\n" "$@" >> "{self.migration_log}"\n'
            'if [ "${FAKE_MIGRATION_DELETE:-0}" = 1 ] && [ "${FAKE_MIGRATION_RC:-0}" = 0 ]; then\n'
            '    rm -f "$FAKE_POLICY_CONF" "$FAKE_RUNTIME_STATE" "$FAKE_CONFLICT_STATE"\n'
            "fi\n"
            'exit "${FAKE_MIGRATION_RC:-0}"\n',
        )
        _write_executable(
            self.helper,
            "#!/bin/sh\n"
            f'printf "cu-fix %s\\n" "$*" >> "{self.command_log}"\n'
            'exit "${FAKE_RADV_RC:-0}"\n',
        )

    def prepare_install(self, desktop_user="deskuser"):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "backup").mkdir(exist_ok=True)
        (self.state_dir / "backup/libvulkan_radeon.so.stock").write_text("stock")
        (self.state_dir / "runtime-state.json").write_text("{}")
        (self.state_dir / "conflict-state.json").write_text("{}")
        self.policy_dir.mkdir(parents=True, exist_ok=True)
        (self.policy_dir / "policy.conf").write_text("[policy]\n")
        (self.policy_dir / "desktop-user").write_text(desktop_user + "\n")
        self.payload_dir.mkdir(parents=True, exist_ok=True)
        (self.payload_dir / "libvulkan_radeon.so").write_text("patched")
        self.fallback.write_text("module")
        integration = (
            self.sysroot / "etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf"
        )
        integration.parent.mkdir(parents=True, exist_ok=True)
        integration.write_text("policy")
        extension = (
            self.desktop_home
            / ".local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10"
        )
        extension.mkdir(parents=True, exist_ok=True)
        (extension / "extension.js").write_text("// osd\n")

    def run_uninstall(self, *, sudo_user="", radv_rc=0, migration_rc=0,
                      migration_delete=False):
        env = {
            **os.environ,
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "SUDO_USER": sudo_user,
            "FAKE_COMMAND_LOG": str(self.command_log),
            "FAKE_MIGRATION_LOG": str(self.migration_log),
            "FAKE_RUNUSER_LOG": str(self.runuser_log),
            "FAKE_DEPMOD_LOG": str(self.depmod_log),
            "FAKE_RADV_RC": str(radv_rc),
            "FAKE_MIGRATION_RC": str(migration_rc),
            "FAKE_MIGRATION_DELETE": "1" if migration_delete else "0",
            "FAKE_POLICY_CONF": str(self.policy_dir / "policy.conf"),
            "FAKE_RUNTIME_STATE": str(self.state_dir / "runtime-state.json"),
            "FAKE_CONFLICT_STATE": str(self.state_dir / "conflict-state.json"),
        }
        return subprocess.run(
            ["/bin/bash", str(self.repo / "uninstall.sh")],
            env=env, capture_output=True, text=True,
        )

    def test_failed_restore_preserves_state_and_retry_cleans_up(self):
        self.prepare_install()
        result = self.run_uninstall(radv_rc=1, migration_rc=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Error:", result.stderr)
        for path in (
            self.state_dir / "runtime-state.json",
            self.state_dir / "conflict-state.json",
            self.state_dir / "backup/libvulkan_radeon.so.stock",
            self.policy_dir / "policy.conf",
            self.policy_dir / "desktop-user",
            self.helper,
            self.payload_dir / "libvulkan_radeon.so",
            self.fallback,
        ):
            self.assertTrue(path.exists(), path)
        integration = (
            self.sysroot / "etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf"
        )
        self.assertFalse(integration.exists())

        result = self.run_uninstall(
            radv_rc=0, migration_rc=0, migration_delete=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_dir.exists())
        self.assertFalse(self.policy_dir.exists())
        self.assertFalse(self.helper.exists())
        self.assertFalse((self.sysroot / "usr/local/lib/tm2119-power").exists())

    def test_radv_failure_with_successful_migration_preserves_state(self):
        self.prepare_install()
        result = self.run_uninstall(
            radv_rc=1, migration_rc=0, migration_delete=True
        )
        self.assertNotEqual(result.returncode, 0)
        for path in (
            self.state_dir / "runtime-state.json",
            self.state_dir / "conflict-state.json",
            self.state_dir / "backup/libvulkan_radeon.so.stock",
            self.policy_dir / "policy.conf",
            self.policy_dir / "desktop-user",
            self.helper,
            self.payload_dir / "libvulkan_radeon.so",
            self.fallback,
        ):
            self.assertTrue(path.exists(), path)

    def test_uses_recorded_desktop_user_with_empty_sudo_user(self):
        self.prepare_install()
        result = self.run_uninstall(sudo_user="")
        self.assertEqual(result.returncode, 0, result.stderr)
        arguments = self.migration_log.read_text().splitlines()
        self.assertIn("--desktop-user", arguments)
        self.assertEqual(
            arguments[arguments.index("--desktop-user") + 1], "deskuser"
        )
        self.assertIn("--auto-power-ext-dir", arguments)
        self.assertEqual(
            arguments[arguments.index("--auto-power-ext-dir") + 1],
            str(
                self.desktop_home
                / ".local/share/gnome-shell/extensions/auto-power-profile@dmy3k.github.io"
            ),
        )
        self.assertIn("runuser -u deskuser", self.runuser_log.read_text())

    def test_recorded_desktop_user_overrides_different_sudo_user(self):
        self.prepare_install()
        result = self.run_uninstall(sudo_user="otheruser")
        self.assertEqual(result.returncode, 0, result.stderr)
        arguments = self.migration_log.read_text().splitlines()
        self.assertEqual(
            arguments[arguments.index("--desktop-user") + 1], "deskuser"
        )
        self.assertIn("runuser -u deskuser", self.runuser_log.read_text())

    def test_removes_every_recorded_acpi_module_and_table_aml(self):
        self.prepare_install()
        modules = [
            self.sysroot / "lib/modules/6.1.0-test/extra/acpi_call.ko",
            self.sysroot / "lib/modules/6.2.0-test/extra/acpi_call.ko",
        ]
        for module in modules:
            module.parent.mkdir(parents=True, exist_ok=True)
            module.write_text("ko")
        (self.state_dir / "acpi-call-modules").write_text(
            "\n".join(str(module) for module in modules) + "\n"
        )
        legacy = self.sysroot / "lib/modules/6.0.0-test/extra/acpi_call.ko"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("ko")
        (self.state_dir / "acpi-call-module").write_text(str(legacy) + "\n")
        table = self.sysroot / "sys/kernel/config/acpi/table/tm2119"
        table.mkdir(parents=True)
        (table / "aml").write_text("aml")

        result = self.run_uninstall()
        self.assertEqual(result.returncode, 0, result.stderr)
        for module in (*modules, legacy):
            self.assertFalse(module.exists(), module)
        depmod = self.depmod_log.read_text()
        for kernel in ("6.0.0-test", "6.1.0-test", "6.2.0-test"):
            self.assertIn(kernel, depmod)
        self.assertFalse((table / "aml").exists())
        self.assertFalse(table.exists())


if __name__ == "__main__":
    unittest.main()
