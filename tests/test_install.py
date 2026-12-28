import os
import re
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

FORBIDDEN_MESA_TOKENS = (
    "build-install-radv-rembrandt",
    "mesa-rembrandt-empty-sa-ps-cu-mask",
    "TM2119_MESA_",
    "Mesa 26.2.6",
)
HISTORY_ALLOWLIST = Path("docs/maintenance/build-and-cleanup.md")


def current_human_docs():
    docs = [
        ROOT / "README.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "AGENTS.md",
        ROOT / "dmem-priority/README.md",
        ROOT / "tools/README.md",
    ]
    for pattern in (
        "docs/user/*.md",
        "docs/architecture/*.md",
        "docs/operations/*.md",
        "docs/maintenance/*.md",
    ):
        docs.extend(sorted(ROOT.glob(pattern)))
    return [path for path in docs if path != ROOT / HISTORY_ALLOWLIST]


class ServiceUnitTests(unittest.TestCase):
    def test_service_is_pulled_by_graphical_target_to_avoid_ppd_ordering_cycle(self):
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()

        self.assertIn("After=power-profiles-daemon.service", service)
        self.assertIn("WantedBy=graphical.target", service)
        self.assertNotIn("WantedBy=multi-user.target", service)

    def test_rembrandt_fixed_distro_radv_provisioning_is_wired_in(self):
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()
        install = (ROOT / "install.sh").read_text()

        self.assertIn("ExecStartPre=-/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertNotIn("ExecStartPre=/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertIn("ExecStartPre=/usr/local/bin/tm2119-acpi-provision", service)
        self.assertLess(
            service.index("ExecStartPre=/usr/local/bin/tm2119-acpi-provision"),
            service.index("ExecStartPre=-/usr/local/bin/tm2119-cu-fix fix"),
        )
        self.assertIn('"$ROOT/scripts/provision-fixed-radv.sh"', install)
        self.assertIn(
            'install -m 0644 "$ROOT/scripts/common.sh" /usr/local/lib/tm2119-power/common.sh',
            install,
        )
        self.assertIn(
            'install -m 0755 "$ROOT/scripts/tm2119-cu-fix.sh" /usr/local/bin/tm2119-cu-fix',
            install,
        )
        self.assertIn(
            "unset VK_ICD_FILENAMES VK_DRIVER_FILES\n/usr/local/bin/tm2119-cu-fix fix\n",
            install,
        )
        self.assertNotIn("build-install-radv-rembrandt.sh", install)
        self.assertNotIn("install_mesa_build_dependencies", install)
        self.assertNotIn("tm2119-cu-fix restore", install)
        self.assertFalse((ROOT / "scripts/build-install-radv-rembrandt.sh").exists())
        self.assertFalse((ROOT / "patches/mesa-rembrandt-empty-sa-ps-cu-mask.patch").exists())

    def test_default_flow_has_no_manual_mesa_source_build_references(self):
        for relative in (
            "install.sh",
            "uninstall.sh",
            "scripts/common.sh",
        ):
            content = (ROOT / relative).read_text()
            for token in FORBIDDEN_MESA_TOKENS:
                self.assertNotIn(token, content, f"{relative} must not mention {token!r}")
        self.assertNotIn("install_mesa_build_dependencies", (ROOT / "scripts/common.sh").read_text())

    def test_current_human_docs_have_no_removed_mesa_references(self):
        for path in current_human_docs():
            relative = path.relative_to(ROOT).as_posix()
            content = path.read_text()
            for token in FORBIDDEN_MESA_TOKENS:
                self.assertNotIn(
                    token, content, f"{relative} must not mention {token!r}"
                )

    def test_build_cleanup_allowlist_is_explicit_history_not_buildable(self):
        history_doc = (ROOT / HISTORY_ALLOWLIST).read_text()
        normalized = re.sub(r"\s+", " ", history_doc)
        for token in FORBIDDEN_MESA_TOKENS:
            self.assertIn(
                token, history_doc,
                f"{HISTORY_ALLOWLIST} should document removed token {token!r}",
            )
        self.assertIn("not buildable", normalized)
        self.assertIn("removed", normalized.lower())
        self.assertNotIn("scripts/build-install-radv-rembrandt", history_doc)
        self.assertNotIn("build-install-radv-rembrandt.sh", history_doc)

    def test_ensure_acpi_reports_missing_module_without_legacy_insmod(self):
        with tempfile.TemporaryDirectory() as temporary:
            aml = Path(temporary) / "tm2119-runtime.aml"
            aml.write_bytes(b"AML")
            backend = SystemBackend(aml_path=aml)
            with patch("tm2119_power.system.ACPI_CALL") as acpi_call, \
                patch("tm2119_power.system.ACPI_TABLE") as table, \
                patch("tm2119_power.system.subprocess.run") as run:
                acpi_call.exists.return_value = False
                table.exists.return_value = False
                with self.assertRaises(RuntimeError) as caught:
                    backend.ensure_acpi()
                commands = [call.args[0] for call in run.call_args_list]
                self.assertIn(["modprobe", "acpi_call"], commands)
                self.assertFalse(any(command[0] == "insmod" for command in commands))
                self.assertIn("tm2119-acpi-provision", str(caught.exception))
                self.assertFalse(table.mkdir.called)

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
    def test_install_wires_dkms_provisioning_and_helper(self):
        install = (ROOT / "install.sh").read_text()
        self.assertIn("ACPI_DKMS_NAME=tm2119_acpi_call", install)
        self.assertIn("ACPI_DKMS_VERSION=1.2.2", install)
        self.assertIn('ACPI_SOURCE_DIR="/usr/src/${ACPI_DKMS_NAME}-${ACPI_DKMS_VERSION}"', install)
        self.assertIn('"$ROOT/acpi-call/acpi_call.c" "$ROOT/acpi-call/Makefile"', install)
        self.assertIn('"$ROOT/acpi-call/dkms.conf"', install)
        self.assertIn('"$ROOT/scripts/tm2119-acpi-provision.sh"', install)
        self.assertIn('dkms add -m "$ACPI_DKMS_NAME" -v "$ACPI_DKMS_VERSION"', install)
        self.assertIn('rm -f "$FALLBACK_ACPI_KO"', install)
        self.assertNotIn('make -C "$ACPI_BUILD"', install)
        self.assertNotIn("FALLBACK_ACPI_KO=/usr/local/lib/tm2119-power/acpi_call.ko\nACPI_MODULE_INFO", install)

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


    def _run_install_script(
        self,
        *,
        gdbus_body="exit 1\n",
        glib_compile_body=None,
        cp_body=None,
        enable_rc=0,
        existing_files=None,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            commands_log = root / "commands.log"
            gdbus_log = root / "gdbus.log"
            _write_executable(fake_bin / "id", "#!/bin/sh\necho 1000\n")
            _write_executable(
                fake_bin / "gnome-extensions",
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{commands_log}"\n'
                f'if [ "$1" = enable ]; then exit {enable_rc}; fi\n'
                "exit 0\n",
            )
            _write_executable(
                fake_bin / "gdbus",
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{gdbus_log}"\n'
                + gdbus_body,
            )
            _write_executable(fake_bin / "sleep", "#!/bin/sh\nexit 0\n")
            if glib_compile_body is not None:
                _write_executable(
                    fake_bin / "glib-compile-schemas", glib_compile_body
                )
            if cp_body is not None:
                _write_executable(fake_bin / "cp", cp_body)
            runtime = root / "runtime"
            runtime.mkdir()
            bus = runtime / "bus"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(bus))
            server.listen(1)
            home = root / "home"
            home.mkdir()
            extension = (
                home
                / ".local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10"
            )
            if existing_files:
                for name, text in existing_files.items():
                    path = extension / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
            try:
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
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
            finally:
                server.close()
            files = {}
            if extension.exists():
                for path in sorted(extension.rglob("*")):
                    if path.is_file():
                        files[str(path.relative_to(extension))] = (
                            path.read_text(errors="replace")
                        )
            parent = extension.parent
            siblings = (
                sorted(path.name for path in parent.iterdir())
                if parent.exists()
                else []
            )
            commands = (
                commands_log.read_text() if commands_log.exists() else ""
            )
            gdbus_calls = (
                gdbus_log.read_text() if gdbus_log.exists() else ""
            )
            return result, files, commands, gdbus_calls, siblings

    def test_schema_compiles_in_staging_and_swap_removes_backup(self):
        gdbus_body = """case "$*" in
  *"org.tm2119.PowerProfile.GetUiVersion"*) echo "('2',)"; exit 0 ;;
  *"org.tm2119.PowerProfile.GetFocusedWindowState"*) echo "(false, 0, '')"; exit 0 ;;
  *"org.tm2119.PowerProfile.ShowProfile"*) exit 0 ;;
  *"introspect"*) echo "interface org.tm2119.PowerProfile { method GetFocusedWindowState(); method GetUiVersion(); }"; exit 0 ;;
esac
exit 1
"""
        result, files, commands, gdbus_calls, siblings = self._run_install_script(
            gdbus_body=gdbus_body,
            glib_compile_body=(
                "#!/bin/sh\n"
                'printf "compiled" > "$1/gschemas.compiled"\n'
                "exit 0\n"
            ),
            existing_files={
                "extension.js": "// old extension\n",
                "stale.txt": "old file\n",
            },
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("log out and back in", result.stdout.lower())
        self.assertIn("Tm2119PowerIndicator", files["extension.js"])
        self.assertIn("Tm2119PowerIndicator", files["indicator.js"])
        self.assertIn("org.gnome.shell.extensions.xiaomi-power-osd", (
            files["schemas/org.gnome.shell.extensions.xiaomi-power-osd.gschema.xml"]
        ))
        self.assertEqual(files["schemas/gschemas.compiled"], "compiled")
        self.assertNotIn("stale.txt", files)
        self.assertEqual(siblings, ["xiaomi-power-osd@mhe10"])
        self.assertIn("disable xiaomi-power-osd@mhe10", commands)
        self.assertIn("enable xiaomi-power-osd@mhe10", commands)
        self.assertIn("org.tm2119.PowerProfile.ShowProfile", gdbus_calls)
        self.assertIn("org.tm2119.PowerProfile.GetFocusedWindowState", gdbus_calls)
        self.assertIn("org.tm2119.PowerProfile.GetUiVersion", gdbus_calls)

    def test_schema_compile_failure_preserves_previous_extension(self):
        result, files, commands, _gdbus, siblings = self._run_install_script(
            glib_compile_body="#!/bin/sh\nexit 1\n",
            existing_files={
                "extension.js": "// previous extension\n",
                "marker.txt": "keep\n",
            },
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("compile", result.stderr)
        self.assertIn("previous extension preserved", result.stderr)
        self.assertEqual(
            files,
            {
                "extension.js": "// previous extension\n",
                "marker.txt": "keep\n",
            },
        )
        self.assertIn("enable xiaomi-power-osd@mhe10", commands)
        self.assertEqual(siblings, ["xiaomi-power-osd@mhe10"])

    def test_staging_copy_failure_preserves_previous_extension(self):
        result, files, _commands, _gdbus, siblings = self._run_install_script(
            cp_body="#!/bin/sh\nexit 1\n",
            existing_files={"extension.js": "// previous extension\n"},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fail", result.stderr)
        self.assertIn("previous extension preserved", result.stderr)
        self.assertEqual(files, {"extension.js": "// previous extension\n"})
        self.assertEqual(siblings, ["xiaomi-power-osd@mhe10"])

    def test_stale_or_missing_ui_probe_warns_for_logout_login(self):
        stale_version = """case "$*" in
  *"org.tm2119.PowerProfile.GetUiVersion"*) echo "('1',)"; exit 0 ;;
  *"org.tm2119.PowerProfile.GetFocusedWindowState"*) echo "(false, 0, '')"; exit 0 ;;
  *"org.tm2119.PowerProfile.ShowProfile"*) exit 0 ;;
  *"introspect"*) echo "interface org.tm2119.PowerProfile { method GetFocusedWindowState(); method GetUiVersion(); }"; exit 0 ;;
esac
exit 1
"""
        result, _files, _commands, gdbus_calls, _siblings = self._run_install_script(
            gdbus_body=stale_version,
            glib_compile_body=(
                "#!/bin/sh\n"
                'printf "compiled" > "$1/gschemas.compiled"\n'
                "exit 0\n"
            ),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("log out and back in", result.stdout.lower())
        self.assertIn("GetUiVersion", result.stdout)
        self.assertIn("org.tm2119.PowerProfile.GetUiVersion", gdbus_calls)

        missing_sensor = """case "$*" in
  *"org.tm2119.PowerProfile.GetUiVersion"*) echo "('2',)"; exit 0 ;;
  *"org.tm2119.PowerProfile.GetFocusedWindowState"*) echo "(false, 0, '')"; exit 0 ;;
  *"org.tm2119.PowerProfile.ShowProfile"*) exit 0 ;;
  *"introspect"*) echo "interface org.tm2119.PowerProfile { method GetUiVersion(); }"; exit 0 ;;
esac
exit 1
"""
        result, _files, _commands, _gdbus, _siblings = self._run_install_script(
            gdbus_body=missing_sensor,
            glib_compile_body=(
                "#!/bin/sh\n"
                'printf "compiled" > "$1/gschemas.compiled"\n'
                "exit 0\n"
            ),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("log out and back in", result.stdout.lower())
        self.assertIn("GetFocusedWindowState", result.stdout)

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
        self.dkms_state = self.root / "dkms-state"
        self.dkms_state.mkdir()
        self.desktop_home = self.sysroot / "home/deskuser"
        self.other_home = self.sysroot / "home/otheruser"
        self.state_dir = self.sysroot / "var/lib/tm2119-power"
        self.policy_dir = self.sysroot / "etc/tm2119-power"
        self.helper = self.sysroot / "usr/local/bin/tm2119-cu-fix"
        self.provision_helper = self.sysroot / "usr/local/bin/tm2119-acpi-provision"
        self.acpi_source = self.sysroot / "usr/src/tm2119_acpi_call-1.2.2"
        self.dkms_tree = self.sysroot / "var/lib/dkms"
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
            ("/usr/src/", f"{self.sysroot / 'usr/src'}/"),
            ("/var/lib/dkms", str(self.dkms_tree)),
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
        _write_executable(
            self.bin / "dkms",
            "#!/bin/sh\n"
            f'printf "dkms %s\\n" "$*" >> "{self.command_log}"\n'
            f'state="{self.dkms_state}"\n'
            'action="$1"; shift\n'
            'module=; version=; kernel=\n'
            'while [ "$#" -gt 0 ]; do\n'
            '    case "$1" in\n'
            '        -m) module="$2"; shift 2 ;;\n'
            '        -v) version="$2"; shift 2 ;;\n'
            '        -k) kernel="$2"; shift 2 ;;\n'
            '        *) shift ;;\n'
            '    esac\n'
            'done\n'
            'case "$action" in\n'
            "    status)\n"
            '        if [ -z "$module" ]; then\n'
            '            if [ -n "${FAKE_OTHER_DKMS_STATUS:-}" ]; then printf "%s\\n" "$FAKE_OTHER_DKMS_STATUS"; fi\n'
            '        elif [ "$module" = tm2119_acpi_call ] && [ -f "$state/registered" ]; then\n'
            '            if [ -f "$state/installed-${kernel:-6.8.0-test}" ]; then\n'
            '                echo "tm2119_acpi_call/1.2.2, ${kernel:-6.8.0-test}, x86_64: installed"\n'
            '            else\n'
            '                echo "tm2119_acpi_call/1.2.2, ${kernel:-6.8.0-test}, x86_64: built"\n'
            '            fi\n'
            '        fi\n'
            '        exit 0 ;;\n'
            "    add)\n"
            '        : > "$state/registered"; exit 0 ;;\n'
            "    build)\n"
            '        : > "$state/built-${kernel:-6.8.0-test}"; exit 0 ;;\n'
            "    install)\n"
            '        if [ "${FAKE_DKMS_INSTALL_RC:-0}" != 0 ]; then exit "${FAKE_DKMS_INSTALL_RC}"; fi\n'
            '        : > "$state/installed-${kernel:-6.8.0-test}"; exit 0 ;;\n'
            "    remove)\n"
            '        if [ "${FAKE_DKMS_REMOVE_RC:-0}" != 0 ]; then echo "dkms remove failed" >&2; exit "${FAKE_DKMS_REMOVE_RC}"; fi\n'
            '        rm -f "$state/registered" "$state"/installed-*; exit 0 ;;\n'
            "esac\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "rpm",
            "#!/bin/sh\n"
            f'printf "rpm %s\\n" "$*" >> "{self.command_log}"\n'
            'case "$1" in\n'
            "    -q)\n"
            '        for package in ${FAKE_RPM_INSTALLED:-}; do\n'
            '            for arg in "$@"; do [ "$arg" = "$package" ] && exit 0; done\n'
            '        done\n'
            "        exit 1 ;;\n"
            "    -qf)\n"
            '        if [ -n "${FAKE_RPM_OWNER:-}" ]; then echo "$FAKE_RPM_OWNER"; exit 0; fi\n'
            "        exit 1 ;;\n"
            "esac\n"
            "exit 1\n",
        )
        _write_executable(
            self.bin / "modinfo",
            "#!/bin/sh\n"
            f'printf "modinfo %s\\n" "$*" >> "{self.command_log}"\n'
            'if [ -n "${FAKE_MODINFO_PATH:-}" ]; then echo "$FAKE_MODINFO_PATH"; exit 0; fi\n'
            "exit 1\n",
        )
        _write_executable(
            self.bin / "rm",
            "#!/bin/sh\n"
            'for arg in "$@"; do\n'
            '    if [ -n "${FAKE_RM_FAIL_PATH:-}" ] && [ "$arg" = "$FAKE_RM_FAIL_PATH" ]; then\n'
            "        exit 1\n"
            "    fi\n"
            "done\n"
            f'exec "{shutil.which("rm")}" "$@"\n',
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
                      migration_delete=False, dkms_remove_rc=0, extra_env=None):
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
            "FAKE_DKMS_REMOVE_RC": str(dkms_remove_rc),
            "FAKE_POLICY_CONF": str(self.policy_dir / "policy.conf"),
            "FAKE_RUNTIME_STATE": str(self.state_dir / "runtime-state.json"),
            "FAKE_CONFLICT_STATE": str(self.state_dir / "conflict-state.json"),
        }
        if extra_env:
            env.update({key: str(value) for key, value in extra_env.items()})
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

    def test_uninstall_removes_legacy_overrides_and_payload_only_after_success(self):
        self.prepare_install()
        overrides = (
            self.sysroot / "etc/environment.d/90-tm2119-radv.conf",
            self.sysroot / "etc/profile.d/tm2119-radv.sh",
            self.sysroot / "usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json",
        )
        for path in overrides:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("legacy override\n")
        fixed_package_driver = self.sysroot / "usr/lib64/libvulkan_radeon.so"
        fixed_package_driver.parent.mkdir(parents=True, exist_ok=True)
        fixed_package_driver.write_text("fixed distribution driver\n")

        failed = self.run_uninstall(radv_rc=1, migration_rc=0)
        self.assertNotEqual(failed.returncode, 0)
        for path in overrides:
            self.assertTrue(path.exists(), path)
        self.assertTrue(self.payload_dir.exists())
        self.assertTrue(self.helper.exists())
        self.assertTrue((self.state_dir / "backup/libvulkan_radeon.so.stock").exists())

        result = self.run_uninstall(radv_rc=0, migration_rc=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in overrides:
            self.assertFalse(path.exists(), path)
        self.assertFalse(self.payload_dir.exists())
        self.assertFalse(self.helper.exists())
        self.assertFalse(self.state_dir.exists())
        self.assertEqual(fixed_package_driver.read_text(), "fixed distribution driver\n")
        # Uninstall never swaps/removes distribution RADV packages.
        self.assertNotIn("dnf", self.command_log.read_text())
        self.assertNotIn("apt-get", self.command_log.read_text())
        self.assertNotIn("pacman", self.command_log.read_text())

    def write_cu_fix_helper(self, *, gpu_info, driver64, extra_env=None):
        patched64 = self.payload_dir / "libvulkan_radeon.so"
        backup64 = self.state_dir / "backup/libvulkan_radeon.so.stock"
        env_lines = []
        if not (extra_env and "TM2119_RADV_DRIVER_PATHS" in extra_env):
            env_lines.extend([
                f"TM2119_RADV_DRIVER={driver64}",
                f"TM2119_RADV_PATCHED={patched64}",
                f"TM2119_RADV_BACKUP={backup64}",
            ])
        env_lines += [
            f"TM2119_RADV_PATCHED_DIR={self.payload_dir}",
            f"TM2119_RADV_BACKUP_DIR={self.state_dir / 'backup'}",
            f"TM2119_RADV_FIXED_MANIFEST={self.state_dir / 'fixed-radv.manifest'}",
            f"TM2119_VULKANINFO={self.bin / 'vulkaninfo'}",
        ]
        for key, value in (extra_env or {}).items():
            env_lines.append(f"{key}={value}")
        quoted = " ".join(
            '"%s"' % item.replace('"', '\"') for item in env_lines
        )
        self.helper.write_text(
            "#!/bin/sh\nexec env " + quoted +
            f' /bin/bash "{ROOT / "scripts/tm2119-cu-fix.sh"}" "$@"\n'
        )
        self.helper.chmod(0o755)
        _write_executable(
            self.bin / "vulkaninfo",
            "#!/bin/sh\n"
            "[ \"${RADV_DEBUG:-}\" = info ] || exit 0\n"
            "cat >&2 <<'EOF'\n"
            f"{gpu_info}EOF\n",
        )

    def test_uninstall_leaves_verified_fixed_driver_and_retires_legacy_state(self):
        self.prepare_install()
        fixed_driver = self.root / "drivers/libvulkan_radeon.so"
        fixed_driver.parent.mkdir(parents=True)
        fixed_driver.write_text("fixed distribution driver\n")
        fixed_hash = __import__("hashlib").sha256(fixed_driver.read_bytes()).hexdigest()
        (self.state_dir / "fixed-radv.manifest").write_text(
            f"{fixed_driver}\t{fixed_hash}\n"
        )
        old_backup = self.state_dir / "backup/libvulkan_radeon.so.stock"
        old_backup.write_text("pre-fix stock backup\n")
        self.write_cu_fix_helper(
            gpu_info=(
                "GPU0:\n    vendorID = 0x1002\n    deviceID = 0x1681\n"
                "    cu_mask[SE0][SA0] = 0x3f (6)\n"
                "    cu_mask[SE0][SA1] = 0x0 (0)\n"
                "    min_good_cu_per_sa = 2\n    max_sa_per_se = 2\n"
            ),
            driver64=fixed_driver,
        )
        result = self.run_uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(fixed_driver.read_text(), "fixed distribution driver\n")
        self.assertFalse(old_backup.exists())
        self.assertFalse(self.payload_dir.exists())
        self.assertFalse(self.state_dir.exists())
        self.assertFalse(self.helper.exists())

    def test_uninstall_rolls_back_legacy_patched_driver_by_hash(self):
        self.prepare_install()
        legacy_driver = self.root / "drivers/libvulkan_radeon.so"
        legacy_driver.parent.mkdir(parents=True)
        legacy_driver.write_bytes((self.payload_dir / "libvulkan_radeon.so").read_bytes())
        backup = self.state_dir / "backup/libvulkan_radeon.so.stock"
        backup.write_text("stock distribution driver\n")
        self.write_cu_fix_helper(
            gpu_info=(
                "GPU0:\n    vendorID = 0x1002\n    deviceID = 0x1681\n"
                "    cu_mask[SE0][SA0] = 0x3f (6)\n"
                "    cu_mask[SE0][SA1] = 0x0 (0)\n"
                "    min_good_cu_per_sa = 2\n    max_sa_per_se = 2\n"
            ),
            driver64=legacy_driver,
        )
        result = self.run_uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(legacy_driver.read_text(), "stock distribution driver\n")
        self.assertFalse(self.payload_dir.exists())
        self.assertFalse(self.state_dir.exists())

    def test_uninstall_handles_mixed_fixed_and_legacy_paths_independently(self):
        self.prepare_install()
        fixed_driver = self.root / "drivers64/libvulkan_radeon.so"
        legacy_driver = self.root / "drivers32/libvulkan_radeon.so"
        fixed_driver.parent.mkdir(parents=True)
        legacy_driver.parent.mkdir(parents=True)
        fixed_driver.write_text("fixed 64-bit distribution driver\n")
        fixed_hash = __import__("hashlib").sha256(fixed_driver.read_bytes()).hexdigest()
        (self.state_dir / "fixed-radv.manifest").write_text(
            f"{fixed_driver}\t{fixed_hash}\n"
        )
        patched32 = self.payload_dir / "i686/libvulkan_radeon.so"
        patched32.parent.mkdir(parents=True)
        patched32.write_text("legacy patched 32-bit\n")
        legacy_driver.write_text("legacy patched 32-bit\n")
        backup32 = self.state_dir / "backup/libvulkan_radeon.so.stock.i686"
        backup32.write_text("stock 32-bit driver\n")
        self.write_cu_fix_helper(
            gpu_info=(
                "GPU0:\n    vendorID = 0x1002\n    deviceID = 0x1681\n"
                "    cu_mask[SE0][SA0] = 0x3f (6)\n"
                "    cu_mask[SE0][SA1] = 0x0 (0)\n"
                "    min_good_cu_per_sa = 2\n    max_sa_per_se = 2\n"
            ),
            driver64=fixed_driver,
            extra_env={
                "TM2119_RADV_DRIVER_PATHS": f"{fixed_driver}:{legacy_driver}",
            },
        )
        result = self.run_uninstall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(fixed_driver.read_text(), "fixed 64-bit distribution driver\n")
        self.assertEqual(legacy_driver.read_text(), "stock 32-bit driver\n")
        self.assertFalse(self.state_dir.exists())
        self.assertFalse(self.payload_dir.exists())

    def test_uninstall_preserves_state_for_unknown_legacy_driver_hash(self):
        self.prepare_install()
        legacy_driver = self.root / "drivers/libvulkan_radeon.so"
        legacy_driver.parent.mkdir(parents=True)
        legacy_driver.write_text("unknown stock driver\n")
        backup = self.state_dir / "backup/libvulkan_radeon.so.stock"
        backup.write_text("stock distribution driver\n")
        self.write_cu_fix_helper(
            gpu_info=(
                "GPU0:\n    vendorID = 0x1002\n    deviceID = 0x1681\n"
                "    cu_mask[SE0][SA0] = 0x3f (6)\n"
                "    cu_mask[SE0][SA1] = 0x0 (0)\n"
                "    min_good_cu_per_sa = 2\n    max_sa_per_se = 2\n"
            ),
            driver64=legacy_driver,
        )
        result = self.run_uninstall()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("preserved for retry", result.stderr)
        self.assertEqual(legacy_driver.read_text(), "unknown stock driver\n")
        self.assertTrue(backup.exists())
        self.assertTrue(self.payload_dir.exists())
        self.assertTrue(self.state_dir.exists())
        for override in (
            self.sysroot / "etc/environment.d/90-tm2119-radv.conf",
            self.sysroot / "etc/profile.d/tm2119-radv.sh",
            self.sysroot / "usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json",
        ):
            if override.exists():
                self.fail(f"uninstall removed recovery override {override} on failure")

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

    def prepare_acpi_recovery_artifacts(self):
        self.provision_helper.parent.mkdir(parents=True, exist_ok=True)
        self.provision_helper.write_text("#!/bin/sh\nexit 0\n")
        self.provision_helper.chmod(0o755)
        self.acpi_source.mkdir(parents=True, exist_ok=True)
        (self.acpi_source / "dkms.conf").write_text('PACKAGE_NAME="tm2119_acpi_call"\n')
        (self.dkms_tree / "tm2119_acpi_call/1.2.2").mkdir(parents=True, exist_ok=True)

    def test_removes_own_dkms_source_helper_and_preserves_reused_provider(self):
        self.prepare_install()
        self.prepare_acpi_recovery_artifacts()
        (self.dkms_state / "registered").write_text("")
        (self.dkms_state / "installed-6.8.0-test").write_text("")
        legacy = self.sysroot / "lib/modules/6.9.0-test/extra/acpi_call.ko"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("legacy")
        provider = self.sysroot / "lib/modules/6.8.0-test/updates/dkms/acpi_call.ko"
        provider.parent.mkdir(parents=True, exist_ok=True)
        provider.write_text("provider")
        (self.state_dir / "acpi-call-modules").write_text(
            f"{legacy}\n{provider}\n"
        )

        result = self.run_uninstall(extra_env={
            "FAKE_OTHER_DKMS_STATUS": "acpi-call/0.1, 6.8.0-test, x86_64: installed",
            "FAKE_MODINFO_PATH": str(provider),
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.command_log.read_text()
        self.assertIn(
            "dkms remove -m tm2119_acpi_call -v 1.2.2 --all", log
        )
        self.assertFalse(legacy.exists())
        self.assertTrue(provider.exists())
        self.assertFalse(self.acpi_source.exists())
        self.assertFalse(self.provision_helper.exists())
        self.assertFalse(self.fallback.exists())
        self.assertFalse(self.state_dir.exists())
        self.assertFalse((self.dkms_tree / "tm2119_acpi_call/1.2.2").exists())

    def test_dkms_remove_failure_preserves_recovery_state_and_retry_succeeds(self):
        self.prepare_install()
        self.prepare_acpi_recovery_artifacts()
        (self.dkms_state / "registered").write_text("")
        module = self.sysroot / "lib/modules/6.8.0-test/extra/acpi_call.ko"
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_text("ko")
        (self.state_dir / "acpi-call-modules").write_text(str(module) + "\n")

        result = self.run_uninstall(dkms_remove_rc=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Error:", result.stderr)
        self.assertIn("DKMS registration", result.stderr)
        self.assertTrue(module.exists())
        self.assertTrue(self.acpi_source.exists())
        self.assertTrue(self.provision_helper.exists())
        self.assertTrue((self.state_dir / "acpi-call-modules").exists())
        self.assertTrue(self.fallback.exists())

        result = self.run_uninstall(dkms_remove_rc=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(module.exists())
        self.assertFalse(self.acpi_source.exists())
        self.assertFalse(self.provision_helper.exists())
        self.assertFalse(self.state_dir.exists())
        self.assertFalse(self.fallback.exists())

    def test_legacy_module_cleanup_failure_preserves_state_and_retry_succeeds(self):
        self.prepare_install()
        self.prepare_acpi_recovery_artifacts()
        module = self.sysroot / "lib/modules/6.8.0-test/extra/acpi_call.ko"
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_text("ko")
        (self.state_dir / "acpi-call-modules").write_text(str(module) + "\n")

        result = self.run_uninstall(extra_env={"FAKE_RM_FAIL_PATH": str(module)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed to remove legacy acpi_call module", result.stderr)
        self.assertTrue(module.exists())
        self.assertTrue(self.acpi_source.exists())
        self.assertTrue(self.provision_helper.exists())
        self.assertTrue((self.state_dir / "acpi-call-modules").exists())

        result = self.run_uninstall()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(module.exists())
        self.assertFalse(self.acpi_source.exists())
        self.assertFalse(self.provision_helper.exists())
        self.assertFalse(self.state_dir.exists())

    def test_radv_failure_preserves_acpi_source_and_helper_for_retry(self):
        self.prepare_install()
        self.prepare_acpi_recovery_artifacts()
        result = self.run_uninstall(radv_rc=1, migration_rc=0, migration_delete=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.acpi_source.exists())
        self.assertTrue(self.provision_helper.exists())
        self.assertTrue(self.fallback.exists())
        result = self.run_uninstall(radv_rc=0, migration_rc=0, migration_delete=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.acpi_source.exists())
        self.assertFalse(self.provision_helper.exists())
        self.assertFalse(self.fallback.exists())

    def test_repeat_uninstall_is_idempotent_without_dkms_registration(self):
        self.prepare_install()
        first = self.run_uninstall()
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.run_uninstall()
        self.assertEqual(second.returncode, 0, second.stderr)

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


class InstallScriptHarness(unittest.TestCase):
    KERNEL = "6.8.0-test"

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sysroot = self.root / "sysroot"
        self.bin = self.root / "bin"
        self.bin.mkdir(parents=True)
        self.command_log = self.root / "commands.log"
        self.desktop_home = self.sysroot / "home/deskuser"
        self.state_dir = self.sysroot / "var/lib/tm2119-power"
        self.policy_dir = self.sysroot / "etc/tm2119-power"
        self.lib_modules = self.sysroot / "lib/modules"
        (self.lib_modules / self.KERNEL / "build").mkdir(parents=True)
        self.dkms_tree = self.sysroot / "var/lib/dkms"
        self.usr_src = self.sysroot / "usr/src"
        self.source_dir = self.usr_src / "tm2119_acpi_call-1.2.2"
        self.fallback = self.sysroot / "usr/local/lib/tm2119-power/acpi_call.ko"
        self.provision_helper = self.sysroot / "usr/local/bin/tm2119-acpi-provision"
        self.dkms_state = self.root / "dkms-state"
        self.dkms_state.mkdir()
        self.board = self.root / "board_name"
        self.board.write_text("TM2119\n")
        (self.sysroot / "etc/modules-load.d").mkdir(parents=True)
        self._write_fakes()
        self._write_repo()

    def tearDown(self):
        self.temporary.cleanup()

    def _fake_logger(self, name, body=""):
        _write_executable(
            self.bin / name,
            "#!/bin/sh\n"
            f'{{ printf "{name}"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            f"{body}\nexit 0\n",
        )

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
            'if [ "$1" = "passwd" ] && [ "$2" = "deskuser" ]; then\n'
            f'    echo "deskuser:x:1000:1000::{self.desktop_home}:/bin/bash"; exit 0\n'
            "fi\n"
            "exit 2\n",
        )
        _write_executable(
            self.bin / "uname",
            "#!/bin/sh\n"
            f'if [ "$1" = "-r" ]; then echo "{self.KERNEL}"; exit 0; fi\n'
            "echo Linux\n",
        )
        for manager in ("pacman", "dnf", "apt-get", "apt-cache"):
            self._fake_logger(manager)
        _write_executable(
            self.bin / "iasl",
            "#!/bin/sh\n"
            f'{{ printf "iasl"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            'prev=\n'
            'for arg in "$@"; do\n'
            '    if [ "$prev" = "-p" ]; then : > "${arg}.aml"; fi\n'
            '    prev="$arg"\n'
            "done\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "dkms",
            "#!/bin/sh\n"
            f'{{ printf "dkms"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            f'state="{self.dkms_state}"\n'
            'action="$1"; shift\n'
            'module=; version=; kernel=\n'
            'while [ "$#" -gt 0 ]; do\n'
            '    case "$1" in\n'
            '        -m) module="$2"; shift 2 ;;\n'
            '        -v) version="$2"; shift 2 ;;\n'
            '        -k) kernel="$2"; shift 2 ;;\n'
            '        *) shift ;;\n'
            '    esac\n'
            'done\n'
            'case "$action" in\n'
            "    status)\n"
            '        if [ -z "$module" ]; then\n'
            '            if [ -n "${FAKE_OTHER_DKMS_STATUS:-}" ]; then printf "%s\\n" "$FAKE_OTHER_DKMS_STATUS"; fi\n'
            '        elif [ "$module" = tm2119_acpi_call ] && [ -f "$state/registered" ]; then\n'
            '            k="${kernel:-${FAKE_KERNEL:-6.8.0-test}}"\n'
            '            if [ -f "$state/installed-$k" ]; then\n'
            '                echo "tm2119_acpi_call/1.2.2, $k, x86_64: installed"\n'
            '            else\n'
            '                echo "tm2119_acpi_call/1.2.2, $k, x86_64: built"\n'
            '            fi\n'
            '        fi\n'
            '        exit 0 ;;\n'
            "    add)\n"
            '        : > "$state/registered"; exit 0 ;;\n'
            "    build)\n"
            '        if [ "${FAKE_DKMS_BUILD_RC:-0}" != 0 ]; then exit "${FAKE_DKMS_BUILD_RC}"; fi\n'
            '        : > "$state/built-${kernel:-${FAKE_KERNEL:-6.8.0-test}}"; exit 0 ;;\n'
            "    install)\n"
            '        if [ -n "${FAKE_LEGACY_COLLISION_PATH:-}" ] && [ -e "$FAKE_LEGACY_COLLISION_PATH" ]; then\n'
            '            echo "legacy module still present at DKMS destination" >&2; exit 9\n'
            "        fi\n"
            '        if [ "${FAKE_DKMS_INSTALL_RC:-0}" != 0 ]; then exit "${FAKE_DKMS_INSTALL_RC}"; fi\n'
            '        : > "$state/installed-${kernel:-${FAKE_KERNEL:-6.8.0-test}}"; exit 0 ;;\n'
            "    remove)\n"
            '        if [ "${FAKE_DKMS_REMOVE_RC:-0}" != 0 ]; then exit "${FAKE_DKMS_REMOVE_RC}"; fi\n'
            '        rm -f "$state/registered" "$state"/installed-*; exit 0 ;;\n'
            "esac\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "modprobe",
            "#!/bin/sh\n"
            f'{{ printf "modprobe"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            'if [ "$1" = "acpi_call" ]; then\n'
            '    if [ "${FAKE_MODPROBE_RC:-0}" != 0 ]; then\n'
            '        printf "%s\\n" "${FAKE_MODPROBE_ERR:-modprobe failed}" >&2\n'
            '        exit "${FAKE_MODPROBE_RC}"\n'
            "    fi\n"
            "fi\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "modinfo",
            "#!/bin/sh\n"
            f'{{ printf "modinfo"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            'if [ -n "${FAKE_MODINFO_PATH:-}" ]; then echo "$FAKE_MODINFO_PATH"; exit 0; fi\n'
            "exit 1\n",
        )
        _write_executable(
            self.bin / "rpm",
            "#!/bin/sh\n"
            f'{{ printf "rpm"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            'case "$1" in\n'
            "    -q)\n"
            '        for package in ${FAKE_RPM_INSTALLED:-}; do\n'
            '            for arg in "$@"; do [ "$arg" = "$package" ] && exit 0; done\n'
            '        done\n'
            "        exit 1 ;;\n"
            "    -qf)\n"
            '        if [ -n "${FAKE_RPM_OWNER:-}" ]; then echo "$FAKE_RPM_OWNER"; exit 0; fi\n'
            "        exit 1 ;;\n"
            "esac\n"
            "exit 1\n",
        )
        _write_executable(
            self.bin / "mokutil",
            "#!/bin/sh\n"
            f'{{ printf "mokutil"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            'if [ "$1" = "--sb-state" ]; then\n'
            '    if [ "${FAKE_SB:-0}" = 1 ]; then echo "SecureBoot enabled"; else echo "SecureBoot disabled"; fi\n'
            "    exit 0\n"
            "fi\n"
            'if [ "$1" = "--test-key" ]; then\n'
            '    if [ "${FAKE_MOK_ENROLLED:-0}" = 1 ]; then echo "$2 is already enrolled"; else echo "$2 is not enrolled"; fi\n'
            "    exit 0\n"
            "fi\n"
            "exit 0\n",
        )
        self._fake_logger("depmod")
        self._fake_logger("systemctl")
        self._fake_logger("busctl")
        _write_executable(
            self.bin / "runuser",
            "#!/bin/sh\n"
            f'{{ printf "runuser"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            'exit "${FAKE_RUNUSER_RC:-0}"\n',
        )
        _write_executable(
            self.bin / "powerprofilesctl",
            "#!/bin/sh\n"
            'if [ "$1" = "get" ]; then echo balanced; fi\n'
            "exit 0\n",
        )
        _write_executable(self.bin / "sleep", "#!/bin/sh\nexit 0\n")
        _write_executable(
            self.bin / "fake-python3",
            "#!/bin/sh\n"
            f'{{ printf "python3"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.command_log}"\n'
            "exit 0\n",
        )

    def _write_repo(self):
        self.repo = self.root / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "acpi-call").mkdir()
        for name in ("acpi_call.c", "Makefile", "dkms.conf"):
            shutil.copy(ROOT / "acpi-call" / name, self.repo / "acpi-call" / name)
        replacements = (
            ("/sys/class/dmi/id/board_name", str(self.board)),
            ("/var/lib/tm2119-power", str(self.state_dir)),
            ("/var/lib/dkms", str(self.dkms_tree)),
            ("/usr/src", str(self.usr_src)),
            ("/etc/", f"{self.sysroot / 'etc'}/"),
            ("/usr/local/", f"{self.sysroot / 'usr/local'}/"),
            ("/usr/share/", f"{self.sysroot / 'usr/share'}/"),
            ("/run/tm2119-power", str(self.sysroot / "run/tm2119-power")),
            ("/lib/modules/", f"{self.lib_modules}/"),
            ("/usr/bin/python3", str(self.bin / "fake-python3")),
        )
        for source, name in (
            (ROOT / "scripts/common.sh", "scripts/common.sh"),
            (ROOT / "install.sh", "install.sh"),
        ):
            text = source.read_text()
            for old, new in replacements:
                text = text.replace(old, new)
            (self.repo / name).write_text(text)
        (self.repo / "scripts/tm2119-power-profile").write_text("#!/bin/sh\nexit 0\n")
        shutil.copy(
            ROOT / "scripts/tm2119-acpi-provision.sh",
            self.repo / "scripts/tm2119-acpi-provision.sh",
        )
        _write_executable(
            self.repo / "scripts/install-power-osd.sh",
            "#!/bin/sh\nexit \"${FAKE_OSD_RC:-0}\"\n",
        )
        for name in (
            "build-install-power-profiles-daemon.sh",
            "provision-fixed-radv.sh",
            "tm2119-cu-fix.sh",
        ):
            _write_executable(self.repo / "scripts" / name, "#!/bin/sh\nexit 0\n")
        (self.repo / "acpi").mkdir()
        (self.repo / "acpi/tm2119-runtime.dsl").write_text("DefinitionBlock {}\n")
        (self.repo / "power/tm2119_power").mkdir(parents=True)
        (self.repo / "power/tm2119_power/__init__.py").write_text("")
        shutil.copy(
            ROOT / "power/optimizulina.py",
            self.repo / "power/optimizulina.py",
        )
        (self.repo / "modules-load").mkdir()
        (self.repo / "modules-load/tm2119-power.conf").write_text("acpi_call\n")
        (self.repo / "systemd").mkdir()
        for name in (
            "tm2119-power-profile.service",
            "power-profiles-daemon.tm2119.conf",
            "org.tm2119.PowerPolicy.conf",
            "org.tm2119.power-policy.policy",
            "50-tm2119-power-policy.rules.in",
        ):
            (self.repo / "systemd" / name).write_text("@DESKTOP_USER@\n")

    def run_install(self, **env_overrides):
        env = {
            **os.environ,
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "SUDO_USER": "deskuser",
            "FAKE_KERNEL": self.KERNEL,
        }
        env.update({key: str(value) for key, value in env_overrides.items()})
        return subprocess.run(
            ["/bin/bash", str(self.repo / "install.sh")],
            env=env, capture_output=True, text=True, timeout=60,
        )


    def test_fresh_install_registers_dkms_removes_legacy_before_install_and_migrates_fallback(self):
        legacy_running = self.lib_modules / self.KERNEL / "extra/acpi_call.ko"
        legacy_older = self.lib_modules / "6.7.0-test/extra/acpi_call.ko"
        legacy_recorded = self.lib_modules / "6.6.0-test/extra/acpi_call.ko"
        for module in (legacy_running, legacy_older, legacy_recorded):
            module.parent.mkdir(parents=True, exist_ok=True)
            module.write_text("ko")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / "acpi-call-module").write_text(str(legacy_recorded) + "\n")
        self.fallback.parent.mkdir(parents=True, exist_ok=True)
        self.fallback.write_text("legacy fallback")

        result = self.run_install(
            FAKE_LEGACY_COLLISION_PATH=str(legacy_running),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for module in (legacy_running, legacy_older, legacy_recorded):
            self.assertFalse(module.exists(), module)
        self.assertFalse(self.fallback.exists())
        for name in ("acpi_call.c", "Makefile", "dkms.conf"):
            self.assertTrue((self.source_dir / name).is_file(), name)
        self.assertTrue(self.provision_helper.is_file())
        log = self.command_log.read_text()
        self.assertIn("dkms [add] [-m] [tm2119_acpi_call] [-v] [1.2.2]", log)
        self.assertIn(
            f"dkms [build] [-m] [tm2119_acpi_call] [-v] [1.2.2] [-k] [{self.KERNEL}]",
            log,
        )
        self.assertIn(
            f"dkms [install] [-m] [tm2119_acpi_call] [-v] [1.2.2] [-k] [{self.KERNEL}]",
            log,
        )
        self.assertIn("modprobe [acpi_call]", log)
        self.assertIn("modprobe [acpi_configfs]", log)

    def test_install_reuses_existing_dkms_provider_without_duplicate_registration(self):
        provider = self.lib_modules / self.KERNEL / "updates/dkms/acpi_call.ko"
        provider.parent.mkdir(parents=True, exist_ok=True)
        provider.write_text("provider")
        legacy = self.lib_modules / "6.7.0-test/extra/acpi_call.ko"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("legacy")
        self.fallback.parent.mkdir(parents=True, exist_ok=True)
        self.fallback.write_text("legacy fallback")

        env = {
            "FAKE_OTHER_DKMS_STATUS": f"acpi-call/0.1, {self.KERNEL}, x86_64: installed",
            "FAKE_MODINFO_PATH": str(provider),
        }
        result = self.run_install(**env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Reusing existing managed acpi_call provider", result.stdout)
        self.assertTrue(provider.is_file())
        self.assertFalse(legacy.exists())
        self.assertFalse(self.fallback.exists())
        self.assertTrue((self.source_dir / "dkms.conf").is_file())
        log = self.command_log.read_text()
        self.assertNotIn("dkms [add] [-m] [tm2119_acpi_call]", log)
        self.assertNotIn("dkms [build] [-m] [tm2119_acpi_call]", log)
        self.assertNotIn("dkms [install] [-m] [tm2119_acpi_call]", log)

        self.command_log.write_text("")
        repeated = self.run_install(**env)
        self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
        self.assertTrue(provider.is_file())
        self.assertNotIn("dkms [add] [-m] [tm2119_acpi_call]", self.command_log.read_text())

    def test_install_reuses_existing_akmods_provider_and_protects_module(self):
        provider = self.lib_modules / self.KERNEL / "extra/acpi_call.ko"
        provider.parent.mkdir(parents=True, exist_ok=True)
        provider.write_text("akmods provider")
        self.fallback.parent.mkdir(parents=True, exist_ok=True)
        self.fallback.write_text("legacy fallback")

        result = self.run_install(
            FAKE_RPM_INSTALLED="kmod-acpi_call",
            FAKE_RPM_OWNER="kmod-acpi_call-1.0",
            FAKE_MODINFO_PATH=str(provider),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Reusing existing managed acpi_call provider", result.stdout)
        self.assertTrue(provider.is_file())
        self.assertFalse(self.fallback.exists())
        self.assertTrue((self.source_dir / "dkms.conf").is_file())
        log = self.command_log.read_text()
        self.assertNotIn("dkms [add] [-m] [tm2119_acpi_call]", log)
        self.assertNotIn("dkms [install] [-m] [tm2119_acpi_call]", log)

    def test_provisioning_failure_keeps_fallback_copy(self):
        self.fallback.parent.mkdir(parents=True, exist_ok=True)
        self.fallback.write_text("legacy fallback")
        result = self.run_install(FAKE_DKMS_INSTALL_RC=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to install tm2119_acpi_call/1.2.2", result.stderr)
        self.assertTrue(self.fallback.is_file())
        self.assertTrue((self.source_dir / "dkms.conf").is_file())
        self.assertIn(
            f"dkms [install] [-m] [tm2119_acpi_call] [-v] [1.2.2] [-k] [{self.KERNEL}]",
            self.command_log.read_text(),
        )

    def test_secure_boot_unenrolled_key_warns_and_continues(self):
        self.dkms_tree.mkdir(parents=True, exist_ok=True)
        mok_pub = self.dkms_tree / "mok.pub"
        mok_pub.write_text("key")
        result = self.run_install(
            FAKE_MODPROBE_RC=1,
            FAKE_MODPROBE_ERR="Key was rejected by service",
            FAKE_SB=1,
            FAKE_MOK_ENROLLED=0,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Warning:", result.stderr)
        self.assertIn("mokutil --import", result.stderr)
        self.assertIn(str(mok_pub), result.stderr)
        self.assertIn("reboot", result.stderr)
        self.assertIn("modprobe [acpi_call]", self.command_log.read_text())

    def test_secure_boot_enrolled_key_still_fails_when_module_does_not_load(self):
        self.dkms_tree.mkdir(parents=True, exist_ok=True)
        (self.dkms_tree / "mok.pub").write_text("key")
        result = self.run_install(
            FAKE_MODPROBE_RC=1,
            FAKE_SB=1,
            FAKE_MOK_ENROLLED=1,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("acpi_call module is not available", result.stderr)

    def test_repeat_install_is_idempotent_and_preserves_dkms_destination(self):
        first = self.run_install()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        destination = self.lib_modules / self.KERNEL / "extra/acpi_call.ko"
        self.assertFalse(destination.exists())
        # Simulate the module installed by DKMS after the first run.
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("dkms module")
        self.command_log.write_text("")

        second = self.run_install()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertTrue(destination.is_file())
        log = self.command_log.read_text()
        self.assertNotIn("dkms [add] [-m] [tm2119_acpi_call]", log)
        self.assertNotIn("dkms [build] [-m] [tm2119_acpi_call]", log)
        self.assertNotIn("dkms [install] [-m] [tm2119_acpi_call]", log)
        self.assertTrue((self.source_dir / "dkms.conf").is_file())
        self.assertTrue(self.provision_helper.is_file())


    def test_osd_install_failure_warns_and_still_restarts_service(self):
        result = self.run_install(FAKE_RUNUSER_RC=7)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Warning:", result.stderr)
        self.assertIn("extension installation failed", result.stderr)
        log = self.command_log.read_text()
        self.assertIn("runuser [-u] [deskuser]", log)
        self.assertIn("scripts/install-power-osd.sh", log)
        self.assertIn(
            "systemctl [reenable] [tm2119-power-profile.service]", log)
        self.assertIn(
            "systemctl [restart] [tm2119-power-profile.service]", log)


if __name__ == "__main__":
    unittest.main()
