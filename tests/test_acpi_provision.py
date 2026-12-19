import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o755)


class DkmsPackagingTests(unittest.TestCase):
    def test_dkms_conf_matches_contract(self):
        conf = (ROOT / "acpi-call/dkms.conf").read_text()
        self.assertIn('PACKAGE_NAME="tm2119_acpi_call"', conf)
        self.assertIn('PACKAGE_VERSION="1.2.2"', conf)
        self.assertIn('BUILT_MODULE_NAME[0]="acpi_call"', conf)
        self.assertIn('DEST_MODULE_LOCATION[0]="/extra"', conf)
        self.assertIn('MAKE="KDIR=/lib/modules/${kernelver}/build make"', conf)
        self.assertIn('AUTOINSTALL="yes"', conf)
        self.assertNotIn("CLEAN", conf)

    def test_makefile_dkms_targets_use_committed_config(self):
        makefile = (ROOT / "acpi-call/Makefile").read_text()
        self.assertNotIn("dkms.conf.in", makefile)
        self.assertNotIn("$(VERSION)", makefile)
        self.assertNotIn("cat VERSION", makefile)
        for target in ("dkms-add:", "dkms-build:", "dkms-install:", "dkms-remove:", "dev:"):
            self.assertIn(target, makefile)
        self.assertIn("dkms add -m tm2119_acpi_call -v 1.2.2", makefile)
        self.assertIn("dkms build -m tm2119_acpi_call -v 1.2.2", makefile)
        self.assertIn("dkms install -m tm2119_acpi_call -v 1.2.2", makefile)
        self.assertIn("dkms remove -m tm2119_acpi_call -v 1.2.2 --all", makefile)

    @unittest.skipUnless(
        shutil.which("dkms") and Path(f"/lib/modules/{os.uname().release}/build").is_dir(),
        "dkms and running-kernel headers are required",
    )
    def test_dkms_accepts_config_and_builds_module_in_sandbox(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "src/tm2119_acpi_call-1.2.2"
            source.mkdir(parents=True)
            for name in ("acpi_call.c", "Makefile", "dkms.conf"):
                shutil.copy(ROOT / "acpi-call" / name, source / name)
            dkmstree = root / "dkms"
            dkmstree.mkdir()
            kernel = os.uname().release
            common = [
                "--sourcetree", str(root / "src"),
                "--dkmstree", str(dkmstree),
                "--installtree", "/lib/modules",
            ]
            added = subprocess.run(
                ["dkms", "add", "-m", "tm2119_acpi_call", "-v", "1.2.2", *common],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(added.returncode, 0, added.stdout + added.stderr)
            built = subprocess.run(
                ["dkms", "build", "-m", "tm2119_acpi_call", "-v", "1.2.2",
                 "-k", kernel, *common],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            modules = list(dkmstree.rglob("acpi_call.ko*"))
            self.assertTrue(modules, "DKMS sandbox build did not produce acpi_call.ko")


class RuntimeDependencyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.log"
        self.lib_modules = self.root / "lib/modules"

    def tearDown(self):
        self.temporary.cleanup()

    def _fake_logger(self, name, extra=""):
        _write_executable(
            self.bin / name,
            "#!/bin/sh\n"
            f'{{ printf "{name}"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            f"{extra}\nexit 0\n",
        )

    def _prepare(self, kernel, *, headers=True, apt_available=()):
        if headers:
            (self.lib_modules / kernel / "build").mkdir(parents=True, exist_ok=True)
        _write_executable(
            self.bin / "uname",
            "#!/bin/sh\n"
            'if [ "$1" = "-r" ]; then echo "$FAKE_KERNEL"; exit 0; fi\n'
            "echo x86_64\n",
        )
        _write_executable(self.bin / "dpkg", "#!/bin/sh\necho amd64\n")
        self._fake_logger("pacman")
        self._fake_logger("dnf")
        self._fake_logger("apt-get")
        available = " ".join(apt_available)
        _write_executable(
            self.bin / "apt-cache",
            "#!/bin/sh\n"
            f'{{ printf "apt-cache"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            'if [ "$1" = "show" ]; then\n'
            f'    for candidate in {available or "__none__"}; do\n'
            '        if [ "$candidate" = "$2" ]; then exit 0; fi\n'
            "    done\n"
            "fi\n"
            "exit 1\n",
        )
        common = (ROOT / "scripts/common.sh").read_text()
        common = common.replace("/lib/modules/", f"{self.lib_modules}/")
        self.common = self.root / "common.sh"
        self.common.write_text(common)

    def _run(self, manager, kernel):
        return subprocess.run(
            [
                "/bin/bash", "-c",
                'set -euo pipefail; source "$1"; install_runtime_dependencies "$2"',
                "bash", str(self.common), manager,
            ],
            env={
                **os.environ,
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "FAKE_KERNEL": kernel,
            },
            capture_output=True, text=True,
        )

    def test_dnf_installs_dkms_exact_and_matched_headers(self):
        self._prepare("6.8.0-test")
        result = self._run("dnf", "6.8.0-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("dnf [install] [-y]", log)
        for argument in (
            "kernel-devel-6.8.0-test", "kernel-devel-matched", "kernel-headers",
            "dkms", "make", "gcc",
        ):
            self.assertIn(f"[{argument}]", log)

    def test_fedora_install_verifies_running_kernel_build_directory(self):
        self._prepare("6.8.0-test", headers=False)
        result = self._run("dnf", "6.8.0-test")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Kernel build directory is missing", result.stderr)
        self.assertIn("6.8.0-test/build", result.stderr)

    def test_pacman_selects_matching_headers_and_dkms(self):
        self._prepare("6.8.0-lts")
        result = self._run("pacman", "6.8.0-lts")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("pacman [-S]", log)
        self.assertIn("[linux-lts-headers]", log)
        self.assertIn("[dkms]", log)

    def test_apt_probes_meta_package_before_installing(self):
        self._prepare(
            "6.8.0-45-generic",
            apt_available=("linux-headers-amd64",),
        )
        result = self._run("apt", "6.8.0-45-generic")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("apt-cache [show] [linux-headers-generic]", log)
        self.assertIn("apt-cache [show] [linux-headers-amd64]", log)
        install_line = next(
            line for line in log.splitlines() if line.startswith("apt-get [install]")
        )
        self.assertIn("[linux-headers-6.8.0-45-generic]", install_line)
        self.assertIn("[linux-headers-amd64]", install_line)
        self.assertIn("[dkms]", install_line)
        self.assertNotIn("[linux-headers-generic]", install_line)

    def test_apt_omits_unavailable_meta_package(self):
        self._prepare("6.8.0-45-generic", apt_available=())
        result = self._run("apt", "6.8.0-45-generic")
        self.assertEqual(result.returncode, 0, result.stderr)
        install_line = next(
            line for line in self.log.read_text().splitlines()
            if line.startswith("apt-get [install]")
        )
        self.assertIn("[linux-headers-6.8.0-45-generic]", install_line)
        self.assertIn("[dkms]", install_line)
        for candidate in (
            "linux-headers-generic", "linux-headers-amd64", "linux-headers-45-generic",
        ):
            self.assertNotIn(f"[{candidate}]", install_line)


class AcpiProvisionHelperTests(unittest.TestCase):
    KERNEL = "6.8.0-test"

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.log"
        self.proc = self.root / "proc/acpi/call"
        self.source = self.root / "usr/src/tm2119_acpi_call-1.2.2"
        self.source.mkdir(parents=True)
        shutil.copy(ROOT / "acpi-call/acpi_call.c", self.source / "acpi_call.c")
        shutil.copy(ROOT / "acpi-call/Makefile", self.source / "Makefile")
        self.dkms_tree = self.root / "var/lib/dkms"
        self.headers = self.root / "lib/modules" / self.KERNEL / "build"
        self.runtime = self.root / "run/tm2119-power/acpi-call"
        self.mok_pub = self.dkms_tree / "mok.pub"
        script = (ROOT / "scripts/tm2119-acpi-provision.sh").read_text()
        for old, new in (
            ("/proc/acpi/call", str(self.proc)),
            ("/usr/src/tm2119_acpi_call-1.2.2", str(self.source)),
            ("/var/lib/dkms", str(self.dkms_tree)),
            ("/lib/modules/", f"{self.root / 'lib/modules'}/"),
            ("/run/tm2119-power/acpi-call", str(self.runtime)),
        ):
            script = script.replace(old, new)
        self.script = self.root / "tm2119-acpi-provision.sh"
        self.script.write_text(script)
        self.script.chmod(0o755)
        self._write_fakes()

    def tearDown(self):
        self.temporary.cleanup()

    def _fake_logger(self, name, body=""):
        _write_executable(
            self.bin / name,
            "#!/bin/sh\n"
            f'{{ printf "{name}"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            f"{body}\nexit 0\n",
        )

    def _write_fakes(self):
        _write_executable(
            self.bin / "uname",
            "#!/bin/sh\n"
            f'if [ "$1" = "-r" ]; then echo "{self.KERNEL}"; exit 0; fi\n'
            "echo x86_64\n",
        )
        _write_executable(
            self.bin / "modprobe",
            "#!/bin/sh\n"
            f'{{ printf "modprobe"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            'if [ "$1" = "acpi_call" ]; then\n'
            '    if [ "${FAKE_MODPROBE_RC:-0}" != 0 ]; then\n'
            '        printf "%s\\n" "${FAKE_MODPROBE_ERR:-modprobe failed}" >&2\n'
            '        exit "${FAKE_MODPROBE_RC}"\n'
            "    fi\n"
            '    if [ "${FAKE_CREATE_PROC:-1}" = 1 ]; then\n'
            f'        mkdir -p "$(dirname "{self.proc}")"; : > "{self.proc}"\n'
            "    fi\n"
            "fi\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "insmod",
            "#!/bin/sh\n"
            f'{{ printf "insmod"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            'if [ "${FAKE_INSMOD_RC:-0}" != 0 ]; then\n'
            '    printf "%s\\n" "${FAKE_INSMOD_ERR:-insmod failed}" >&2\n'
            '    exit "${FAKE_INSMOD_RC}"\n'
            "fi\n"
            'if [ "${FAKE_CREATE_PROC:-1}" = 1 ]; then\n'
            f'    mkdir -p "$(dirname "{self.proc}")"; : > "{self.proc}"\n'
            "fi\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "make",
            "#!/bin/sh\n"
            f'{{ printf "make"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            'if [ "${FAKE_MAKE_RC:-0}" != 0 ]; then echo "make failed" >&2; exit "${FAKE_MAKE_RC}"; fi\n'
            'dir=\n'
            'prev=\n'
            'for arg in "$@"; do\n'
            '    if [ "$prev" = "-C" ]; then dir="$arg"; fi\n'
            '    prev="$arg"\n'
            "done\n"
            '[ -n "$dir" ] && : > "$dir/acpi_call.ko"\n'
            "exit 0\n",
        )
        _write_executable(
            self.bin / "dkms",
            "#!/bin/sh\n"
            f'{{ printf "dkms"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            'case "$1" in\n'
            "    status)\n"
            '        if [ -n "${FAKE_DKMS_STATUS:-}" ]; then printf "%s\\n" "$FAKE_DKMS_STATUS"; fi\n'
            "        exit 0 ;;\n"
            "    build)\n"
            '        if [ "${FAKE_DKMS_BUILD_RC:-0}" != 0 ]; then echo "dkms build failed" >&2; exit "${FAKE_DKMS_BUILD_RC}"; fi\n'
            "        exit 0 ;;\n"
            "    install)\n"
            '        exit "${FAKE_DKMS_INSTALL_RC:-0}" ;;\n'
            "esac\n"
            "exit 0\n",
        )
        _write_executable(
            self.bin / "zstd",
            "#!/bin/sh\n"
            f'{{ printf "zstd"; for arg in "$@"; do printf " [%s]" "$arg"; done; printf "\\n"; }} >> "{self.log}"\n'
            'for arg in "$@"; do last="$arg"; done\n'
            'cat "$last"\n',
        )
        for name in ("depmod", "dracut", "dnf", "apt-get", "pacman"):
            self._fake_logger(name)

    def run_helper(self, **overrides):
        env = {
            **os.environ,
            "PATH": f"{self.bin}:/usr/bin:/bin",
            **{key: str(value) for key, value in overrides.items()},
        }
        return subprocess.run(
            ["/bin/bash", str(self.script)],
            env=env, capture_output=True, text=True,
        )

    def command_log(self):
        return self.log.read_text() if self.log.exists() else ""

    def test_existing_proc_entry_is_fast_path(self):
        self.proc.parent.mkdir(parents=True)
        self.proc.write_text("")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.command_log(), "")

    def test_modprobe_fast_path_skips_builds(self):
        result = self.run_helper(FAKE_MODPROBE_RC=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.command_log()
        self.assertIn("modprobe [acpi_call]", log)
        self.assertNotIn("dkms [build]", log)
        self.assertNotIn("make [", log)

    def test_scoped_dkms_build_loads_module_without_unscoped_install(self):
        module = (
            self.dkms_tree / "tm2119_acpi_call/1.2.2" / self.KERNEL
            / "x86_64/module/acpi_call.ko"
        )
        module.parent.mkdir(parents=True)
        module.write_text("ko")
        result = self.run_helper(
            FAKE_MODPROBE_RC=1,
            FAKE_MODPROBE_ERR="Module acpi_call not found",
            FAKE_DKMS_STATUS=f"tm2119_acpi_call/1.2.2, {self.KERNEL}, x86_64: built",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.command_log()
        self.assertIn(
            f"dkms [build] [-m] [tm2119_acpi_call] [-v] [1.2.2] [-k] [{self.KERNEL}]",
            log,
        )
        self.assertIn(f"insmod [{module}]", log)
        self.assertNotIn("dkms [install]", log)
        self.assertNotIn("autoinstall", log)
        self.assertNotIn("make [", log)
        self.assertNotIn("depmod", log)
        self.assertNotIn("dracut", log)
        for manager in ("dnf", "apt-get", "pacman"):
            self.assertNotIn(manager, log)

    def test_scoped_dkms_decompresses_zstd_module_before_insmod(self):
        module = (
            self.dkms_tree / "tm2119_acpi_call/1.2.2" / self.KERNEL
            / "x86_64/module/acpi_call.ko.zst"
        )
        module.parent.mkdir(parents=True)
        module.write_text("ko")
        result = self.run_helper(
            FAKE_MODPROBE_RC=1,
            FAKE_DKMS_STATUS=f"tm2119_acpi_call/1.2.2, {self.KERNEL}, x86_64: built",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.command_log()
        self.assertIn("zstd [-d] [-c]", log)
        self.assertIn(
            f"insmod [{self.runtime}/{self.KERNEL}/acpi_call.ko]",
            log,
        )

    def test_direct_compile_from_installed_source_loads_runtime_module(self):
        self.headers.mkdir(parents=True)
        result = self.run_helper(
            FAKE_MODPROBE_RC=1,
            FAKE_MODPROBE_ERR="Module acpi_call not found",
            FAKE_DKMS_STATUS="",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.command_log()
        self.assertIn(
            f"make [-C] [{self.runtime}/{self.KERNEL}] [KDIR={self.headers}]",
            log,
        )
        self.assertIn(
            f"insmod [{self.runtime}/{self.KERNEL}/acpi_call.ko]",
            log,
        )
        self.assertNotIn("dkms [build]", log)
        self.assertNotIn("dkms [install]", log)
        self.assertNotIn("depmod", log)
        self.assertNotIn("dracut", log)
        for manager in ("dnf", "apt-get", "pacman"):
            self.assertNotIn(manager, log)

    def test_missing_headers_fails_actionably_without_package_manager(self):
        result = self.run_helper(
            FAKE_MODPROBE_RC=1,
            FAKE_MODPROBE_ERR="Module acpi_call not found",
            FAKE_DKMS_STATUS="",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("matching kernel headers are missing", result.stderr)
        self.assertIn(str(self.headers), result.stderr)
        self.assertIn("does not invoke a package manager", result.stderr)
        log = self.command_log()
        for manager in ("dnf", "apt-get", "pacman"):
            self.assertNotIn(manager, log)
        self.assertNotIn("make [", log)
        self.assertNotIn("dkms [install]", log)
        self.assertNotIn("depmod", log)
        self.assertNotIn("dracut", log)

    def test_signature_failure_reports_mok_enrollment_distinct_from_headers(self):
        self.headers.mkdir(parents=True)
        result = self.run_helper(
            FAKE_MODPROBE_RC=1,
            FAKE_MODPROBE_ERR="Module acpi_call not found",
            FAKE_DKMS_STATUS="",
            FAKE_INSMOD_RC=1,
            FAKE_INSMOD_ERR="insmod: ERROR: could not insert module: Key was rejected by service",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("signature/MOK", result.stderr)
        self.assertIn("mokutil --import", result.stderr)
        self.assertIn(str(self.mok_pub), result.stderr)
        self.assertIn("distinct from missing kernel headers", result.stderr)
        log = self.command_log()
        for manager in ("dnf", "apt-get", "pacman"):
            self.assertNotIn(manager, log)
        self.assertNotIn("depmod", log)
        self.assertNotIn("dracut", log)

    def test_modprobe_signature_failure_takes_priority_over_missing_headers(self):
        result = self.run_helper(
            FAKE_MODPROBE_RC=1,
            FAKE_MODPROBE_ERR="modprobe: Key was rejected by service",
            FAKE_DKMS_STATUS="",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("signature/MOK", result.stderr)
        self.assertIn("mokutil --import", result.stderr)


class AutomaticProvisioningDocumentationTests(unittest.TestCase):
    def test_user_docs_document_automatic_provisioning_and_recovery(self):
        installation = (ROOT / "docs/user/installation.md").read_text()
        troubleshooting = (ROOT / "docs/user/troubleshooting.md").read_text()
        self.assertTrue(installation.strip())
        self.assertTrue(troubleshooting.strip())
        docs = re.sub(r"\s+", " ", installation + "\n" + troubleshooting)
        for needle in (
            "/usr/local/bin/tm2119-acpi-provision",
            "/usr/src/tm2119_acpi_call-1.2.2",
            "/run/tm2119-power/acpi-call/$(uname -r)",
            "dkms build -m tm2119_acpi_call -v 1.2.2",
            "mokutil --import /var/lib/dkms/mok.pub",
            "no manual ACPI build or `./install.sh` rerun is required",
            "never invokes a package manager",
        ):
            self.assertIn(needle, docs)
        self.assertNotIn(
            "rerun `./install.sh` if `acpi_call` is unavailable", docs
        )
        self.assertNotIn(
            "Uses an existing `acpi_call` module or builds the bundled GPL source",
            docs,
        )


if __name__ == "__main__":
    unittest.main()
