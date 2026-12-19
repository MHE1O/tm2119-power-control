import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROVISION = ROOT / "scripts" / "provision-fixed-radv.sh"
CU_FIX = ROOT / "scripts" / "tm2119-cu-fix.sh"
FIXTURE_27 = (
    ROOT / "tests" / "fixtures" / "mesa-vulkan-drivers-git-27.0.0-5-vulkaninfo.txt"
)

AFFECTED_GPU = """GPU0:
    vendorID          = 0x1002
    deviceID          = 0x1681
Shader core info:
    cu_mask[SE0][SA0] = 0x3f \t(6)\tCU_EN = 0x3f
    cu_mask[SE0][SA1] = 0x0 \t(0)\tCU_EN = 0x0
    min_good_cu_per_sa = 2
    max_sa_per_se = 2
"""

FIXED_GPU = AFFECTED_GPU.replace("min_good_cu_per_sa = 2", "min_good_cu_per_sa = 6")

UNAFFECTED_GPU = """GPU0:
    vendorID          = 0x1002
    deviceID          = 0x73bf
Shader core info:
    cu_mask[SE0][SA0] = 0x3f \t(6)\tCU_EN = 0x3f
    min_good_cu_per_sa = 6
    max_sa_per_se = 2
"""


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o755)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ProvisionHarness(unittest.TestCase):
    def setUp(self):
        self.temporary = None
        self._create_harness(tempfile.TemporaryDirectory())

    def tearDown(self):
        if self.temporary is not None:
            self.temporary.cleanup()

    def _create_harness(self, temporary):
        if self.temporary is not None:
            self.temporary.cleanup()
        self.temporary = temporary
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.logs = self.root / "logs"
        self.logs.mkdir()

        self.driver64 = self.root / "lib64/libvulkan_radeon.so"
        self.driver32 = self.root / "lib32/libvulkan_radeon.so"
        self.driver64.parent.mkdir(parents=True)
        self.driver32.parent.mkdir(parents=True)
        self.driver64.write_text("old 64-bit stock driver\n")
        self.driver32.write_text("old 32-bit stock driver\n")

        self.candidate64 = self.root / "candidate-64.so"
        self.candidate32 = self.root / "candidate-32.so"
        self.candidate64.write_text("fixed 64-bit candidate driver\n")
        self.candidate32.write_text("fixed 32-bit candidate driver\n")
        self.artifact64 = self.root / "artifact-64.rpm"
        self.artifact32 = self.root / "artifact-32.rpm"
        self.artifact64.write_text("candidate rpm x86_64\n")
        self.artifact32.write_text("candidate rpm i686\n")

        self.manifest = self.root / "state/fixed-radv.manifest"
        self.legacy_payload = self.root / "legacy/mesa"
        self.legacy_backup = self.root / "legacy/backup"
        self.legacy_payload.mkdir(parents=True)
        (self.legacy_payload / "libvulkan_radeon.so").write_text("legacy payload\n")
        self.legacy_backup.mkdir(parents=True)
        (self.legacy_backup / "libvulkan_radeon.so.stock").write_text(
            "pre-fix legacy backup\n"
        )
        self.overrides = [
            self.root / "legacy/overrides/90-tm2119-radv.conf",
            self.root / "legacy/overrides/tm2119-radv.sh",
            self.root / "legacy/overrides/tm2119_radeon_icd.x86_64.json",
        ]
        for override in self.overrides:
            override.parent.mkdir(parents=True, exist_ok=True)
            override.write_text("legacy override\n")

        self.dnf_log = self.logs / "dnf.log"
        self.dpkg_log = self.logs / "dpkg.log"
        self.apt_log = self.logs / "apt.log"
        self.pacman_log = self.logs / "pacman.log"
        self.vulkaninfo_log = self.logs / "vulkaninfo.log"
        self._write_common_stubs()

    def _write_common_stubs(self):
        _write_executable(
            self.bin / "vulkaninfo",
            f"""#!/bin/sh
printf 'VK_DRIVER_FILES=%s RADV_DEBUG=%s\\n' "${{VK_DRIVER_FILES:-}}" "${{RADV_DEBUG:-}}" >> "{self.vulkaninfo_log}"
if [ -n "${{VK_DRIVER_FILES:-}}" ]; then
    if [ "${{FAKE_CANDIDATE_UNFIXED:-0}}" = 1 ]; then
        cat <<'EOF'
{AFFECTED_GPU}EOF
    elif [ -n "${{FAKE_FIXED_FIXTURE:-}}" ]; then
        cat "$FAKE_FIXED_FIXTURE"
    else
        cat <<'EOF'
{FIXED_GPU}EOF
    fi
    exit 0
fi
case "${{FAKE_ACTIVE_GPU_MODE:-unfixed}}" in
    fixed)
        if [ -n "${{FAKE_FIXED_FIXTURE:-}}" ]; then
            cat "$FAKE_FIXED_FIXTURE"
        else
            cat <<'EOF'
{FIXED_GPU}EOF
        fi
        ;;
    unaffected)
        cat <<'EOF'
{UNAFFECTED_GPU}EOF
        ;;
    *)
        cat <<'EOF'
{AFFECTED_GPU}EOF
        ;;
esac
""",
        )
        _write_executable(
            self.bin / "rpm",
            f"""#!/bin/sh
printf 'rpm %s\\n' "$*" >> "{self.logs / 'rpm.log'}"
path=""
for arg in "$@"; do path="$arg"; done
is32=0
if [ -n "${{FAKE_DRIVER_32:-}}" ] && [ "$path" = "$FAKE_DRIVER_32" ]; then
    is32=1
else
    case "$path" in
        */lib32/libvulkan_radeon.so|*/i386-linux-gnu/libvulkan_radeon.so|*/i686-linux-gnu/libvulkan_radeon.so)
            is32=1
            ;;
    esac
fi
if [ "$is32" = 1 ]; then
    pkg="${{FAKE_RPM_PKG_32:-mesa-vulkan-drivers-git-freeworld}}"
    arch="${{FAKE_RPM_ARCH_32:-i686}}"
else
    pkg="${{FAKE_RPM_PKG_64:-mesa-vulkan-drivers-git-freeworld}}"
    arch="${{FAKE_RPM_ARCH_64:-x86_64}}"
fi
printf '%s %s\\n' "$pkg" "$arch"
""",
        )
        _write_executable(
            self.bin / "rpm2cpio",
            f"""#!/bin/sh
artifact=""
for arg in "$@"; do artifact="$arg"; done
base="${{artifact##*/}}"
case "$base" in
    *i686*|*i386*|*32*)
        mkdir -p usr/lib
        cp "$FAKE_CANDIDATE_32" usr/lib/libvulkan_radeon.so
        ;;
    *)
        mkdir -p usr/lib64
        cp "$FAKE_CANDIDATE_64" usr/lib64/libvulkan_radeon.so
        ;;
esac
exit 0
""",
        )
        _write_executable(self.bin / "cpio", "#!/bin/sh\ncat >/dev/null\nexit 0\n")
        _write_executable(
            self.bin / "dnf",
            f"""#!/bin/sh
printf 'dnf %s\\n' "$*" >> "{self.dnf_log}"
sub="${{1:-}}"
case "$sub" in
    repoquery)
        target=""; arch=""; prev=""
        for arg in "$@"; do
            if [ "$prev" = "--arch" ]; then arch="$arg"; fi
            case "$arg" in --*) ;; *) target="$arg" ;; esac
            prev="$arg"
        done
        if [ -n "${{FAKE_REPOQUERY:-}}" ] && [ -f "$FAKE_REPOQUERY" ]; then
            line="$(awk -F'|' -v p="$target" -v a="$arch" '$1==p && $2==a {{print $3; exit}}' "$FAKE_REPOQUERY")"
            if [ -n "$line" ]; then printf '%s\\n' "$line"; exit 0; fi
        fi
        exit 1
        ;;
    download)
        dest=""; arch=""; prev=""
        for arg in "$@"; do
            if [ "$prev" = "--destdir" ]; then dest="$arg"; fi
            if [ "$prev" = "--arch" ]; then arch="$arg"; fi
            prev="$arg"
        done
        case "$arch" in
            x86_64) src="${{FAKE_RPM_ARTIFACT_64:-}}" ;;
            *) src="${{FAKE_RPM_ARTIFACT_32:-}}" ;;
        esac
        [ -n "$src" ] && [ -f "$src" ] || exit 1
        cp "$src" "$dest/candidate-$arch.rpm"
        exit 0
        ;;
    swap|install|upgrade)
        if [ "${{FAKE_DNF_FAIL:-0}}" = 1 ]; then exit 1; fi
        if [ -n "${{FAKE_DRIVER_64:-}}" ] && [ -n "${{FAKE_INSTALL_64:-}}" ]; then
            cp "$FAKE_INSTALL_64" "$FAKE_DRIVER_64"
        fi
        if [ "${{FAKE_DNF_PARTIAL:-0}}" != 1 ] && [ -n "${{FAKE_DRIVER_32:-}}" ] && [ -n "${{FAKE_INSTALL_32:-}}" ]; then
            cp "$FAKE_INSTALL_32" "$FAKE_DRIVER_32"
        fi
        exit 0
        ;;
esac
exit 1
""",
        )
        _write_executable(
            self.bin / "dpkg",
            f"""#!/bin/sh
printf 'dpkg %s\\n' "$*" >> "{self.dpkg_log}"
path=""
for arg in "$@"; do path="$arg"; done
is32=0
if [ -n "${{FAKE_DRIVER_32:-}}" ] && [ "$path" = "$FAKE_DRIVER_32" ]; then
    is32=1
else
    case "$path" in
        */lib32/libvulkan_radeon.so|*/i386-linux-gnu/libvulkan_radeon.so|*/i686-linux-gnu/libvulkan_radeon.so)
            is32=1
            ;;
    esac
fi
if [ "$is32" = 1 ]; then
    printf 'mesa-vulkan-drivers:i386: %s\\n' "$path"
else
    printf 'mesa-vulkan-drivers:amd64: %s\\n' "$path"
fi
""",
        )
        _write_executable(
            self.bin / "apt-cache",
            f"""#!/bin/sh
printf 'apt-cache %s\\n' "$*" >> "{self.apt_log}"
if [ "${{FAKE_APT_NO_CANDIDATE:-0}}" = 1 ]; then
    printf '  Candidate: (none)\\n'
else
    printf '  Candidate: 26.3.2-1\\n'
fi
""",
        )
        _write_executable(
            self.bin / "apt-get",
            f"""#!/bin/sh
printf 'apt-get %s\\n' "$*" >> "{self.apt_log}"
sub="${{1:-}}"
if [ "$sub" = "download" ]; then
    for arg in "$@"; do spec="$arg"; done
    safe="$(printf '%s' "$spec" | tr ':' '_')"
    printf 'fake deb %s\\n' "$spec" > "./$safe.deb"
    exit 0
fi
if [ "$sub" = "install" ]; then
    if [ "${{FAKE_APT_FAIL:-0}}" = 1 ]; then exit 1; fi
    if [ -n "${{FAKE_DRIVER_64:-}}" ] && [ -n "${{FAKE_INSTALL_64:-}}" ]; then
        cp "$FAKE_INSTALL_64" "$FAKE_DRIVER_64"
    fi
    if [ -n "${{FAKE_DRIVER_32:-}}" ] && [ -n "${{FAKE_INSTALL_32:-}}" ]; then
        cp "$FAKE_INSTALL_32" "$FAKE_DRIVER_32"
    fi
    exit 0
fi
exit 1
""",
        )
        _write_executable(
            self.bin / "dpkg-deb",
            """#!/bin/sh
artifact=""; out=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        -x) artifact="$2"; out="$3"; shift 3 ;;
        *) shift ;;
    esac
done
mkdir -p "$out"
base="${artifact##*/}"
case "$base" in
    *i386*|*i686*)
        mkdir -p "$out/usr/lib/i386-linux-gnu"
        cp "$FAKE_CANDIDATE_32" "$out/usr/lib/i386-linux-gnu/libvulkan_radeon.so"
        ;;
    *)
        mkdir -p "$out/usr/lib/x86_64-linux-gnu"
        cp "$FAKE_CANDIDATE_64" "$out/usr/lib/x86_64-linux-gnu/libvulkan_radeon.so"
        ;;
esac
exit 0
""",
        )
        _write_executable(
            self.bin / "pacman",
            f"""#!/bin/sh
printf 'pacman %s\\n' "$*" >> "{self.pacman_log}"
sub="${{1:-}}"
if [ "$sub" = "-Qoq" ]; then
    path=""
    for arg in "$@"; do path="$arg"; done
    is32=0
    if [ -n "${{FAKE_DRIVER_32:-}}" ] && [ "$path" = "$FAKE_DRIVER_32" ]; then
        is32=1
    else
        case "$path" in
            */lib32/libvulkan_radeon.so|*/i386-linux-gnu/libvulkan_radeon.so|*/i686-linux-gnu/libvulkan_radeon.so)
                is32=1
                ;;
        esac
    fi
    if [ "$is32" = 1 ]; then
        printf 'lib32-vulkan-radeon\\n'
    else
        printf 'vulkan-radeon\\n'
    fi
    exit 0
fi
if [ "$sub" = "-Si" ]; then
    printf 'Version         : 27.0.0-5\\n'
    exit 0
fi
if [ "$sub" = "-Sw" ]; then
    cachedir=""; pkg=""; prev=""
    for arg in "$@"; do
        if [ "$prev" = "--cachedir" ]; then cachedir="$arg"; fi
        case "$arg" in --*) ;; *) pkg="$arg" ;; esac
        prev="$arg"
    done
    printf 'fake pacman artifact %s\\n' "$pkg" > "$cachedir/$pkg-27.0.0-5.pkg.tar.zst"
    exit 0
fi
if [ "$sub" = "-S" ]; then
    if [ "${{FAKE_PACMAN_FAIL:-0}}" = 1 ]; then exit 1; fi
    if [ -n "${{FAKE_DRIVER_64:-}}" ] && [ -n "${{FAKE_INSTALL_64:-}}" ]; then
        cp "$FAKE_INSTALL_64" "$FAKE_DRIVER_64"
    fi
    if [ -n "${{FAKE_DRIVER_32:-}}" ] && [ -n "${{FAKE_INSTALL_32:-}}" ]; then
        cp "$FAKE_INSTALL_32" "$FAKE_DRIVER_32"
    fi
    exit 0
fi
exit 1
""",
        )
        _write_executable(
            self.bin / "bsdtar",
            """#!/bin/sh
artifact=""; out=""; prev=""
for arg in "$@"; do
    if [ "$prev" = "-xf" ]; then artifact="$arg"; fi
    if [ "$prev" = "-C" ]; then out="$arg"; fi
    prev="$arg"
done
base="${artifact##*/}"
case "$base" in
    *lib32*)
        mkdir -p "$out/usr/lib32"
        cp "$FAKE_CANDIDATE_32" "$out/usr/lib32/libvulkan_radeon.so"
        ;;
    *)
        mkdir -p "$out/usr/lib"
        cp "$FAKE_CANDIDATE_64" "$out/usr/lib/libvulkan_radeon.so"
        ;;
esac
exit 0
""",
        )

    def base_env(self, manager):
        env = os.environ.copy()
        env.update({
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "TM2119_PACKAGE_MANAGER": manager,
            "TM2119_VULKANINFO": str(self.bin / "vulkaninfo"),
            "TM2119_RADV_FIXED_MANIFEST": str(self.manifest),
            "TM2119_RADV_PROVISION_TMP": str(self.root / "tmp"),
            "TM2119_RADV_DRIVER_PATHS": f"{self.driver64}:{self.driver32}",
            "TM2119_RADV_PATCHED_DIR": str(self.legacy_payload),
            "TM2119_RADV_BACKUP_DIR": str(self.legacy_backup),
            "TM2119_RADV_OVERRIDE_FILES": ":".join(str(p) for p in self.overrides),
            "FAKE_RPM_ARTIFACT_64": str(self.artifact64),
            "FAKE_RPM_ARTIFACT_32": str(self.artifact32),
            "FAKE_CANDIDATE_64": str(self.candidate64),
            "FAKE_CANDIDATE_32": str(self.candidate32),
            "FAKE_INSTALL_64": str(self.candidate64),
            "FAKE_INSTALL_32": str(self.candidate32),
            "FAKE_DRIVER_64": str(self.driver64),
            "FAKE_DRIVER_32": str(self.driver32),
            "FAKE_REPOQUERY": str(self.root / "repoquery.txt"),
        })
        (self.root / "tmp").mkdir(exist_ok=True)
        return env

    def write_repoquery(self, entries):
        (self.root / "repoquery.txt").write_text(
            "".join(f"{pkg}|{arch}|{output}\n" for pkg, arch, output in entries)
        )

    def run_provision(self, env):
        return subprocess.run(
            ["/bin/bash", str(PROVISION)], env=env, text=True, capture_output=True
        )

    def default_repoquery(self):
        self.write_repoquery([
            (
                "mesa-vulkan-drivers-git",
                "x86_64",
                "mesa-vulkan-drivers-git 27.0.0-5.git.20261209.d3d6efe.fc44 x86_64",
            ),
            (
                "mesa-vulkan-drivers-git",
                "i686",
                "mesa-vulkan-drivers-git 27.0.0-5.git.20261209.d3d6efe.fc44 i686",
            ),
        ])

    def test_nobara_swap_provisions_and_records_verified_hashes(self):
        self.default_repoquery()
        env = self.base_env("dnf")
        env["FAKE_FIXED_FIXTURE"] = str(FIXTURE_27)
        result = self.run_provision(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        dnf_log = self.dnf_log.read_text()
        self.assertIn("swap -y mesa-vulkan-drivers-git-freeworld mesa-vulkan-drivers-git", dnf_log)
        self.assertEqual(dnf_log.count(" swap "), 1)
        self.assertNotIn("dnf upgrade", dnf_log)
        self.assertNotIn("dnf update", dnf_log)
        self.assertNotIn("dnf -y upgrade", dnf_log)
        self.assertEqual(
            self.driver64.read_text(), self.candidate64.read_text()
        )
        self.assertEqual(
            self.driver32.read_text(), self.candidate32.read_text()
        )
        manifest = self.manifest.read_text()
        self.assertIn(f"{self.driver64}\t{_sha256(self.candidate64)}", manifest)
        self.assertIn(f"{self.driver32}\t{_sha256(self.candidate32)}", manifest)
        self.assertNotIn("legacy", manifest)
        # The legacy payload/backup/overrides are retired by `fix` only after
        # provisioning, not by the provisioning helper itself.
        self.assertTrue(self.legacy_payload.exists())
        self.assertTrue(self.legacy_backup.exists())
        # Sandbox verification loaded the extracted 64-bit candidate through a
        # temporary VK_DRIVER_FILES ICD and used the recorded fixed fixture.
        vu_log = self.vulkaninfo_log.read_text()
        self.assertIn("VK_DRIVER_FILES=/", vu_log)
        self.assertIn("VK_DRIVER_FILES= RADV_DEBUG=info", vu_log.splitlines()[0])

    def test_already_fixed_drivers_skip_package_operations(self):
        self.driver64.write_text("fixed distribution driver\n")
        single = self.root / "single/libvulkan_radeon.so"
        single.parent.mkdir(parents=True)
        single.write_text("fixed distribution driver\n")
        env = self.base_env("dnf")
        env.pop("TM2119_RADV_DRIVER_PATHS", None)
        env["TM2119_RADV_DRIVER"] = str(single)
        env["FAKE_ACTIVE_GPU_MODE"] = "fixed"
        result = self.run_provision(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("already verified upstream-fixed", result.stdout)
        self.assertFalse(self.dnf_log.exists())
        self.assertFalse(self.manifest.exists())

    def test_unaffected_topology_skips_provisioning(self):
        env = self.base_env("dnf")
        env["FAKE_ACTIVE_GPU_MODE"] = "unaffected"
        result = self.run_provision(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No affected Rembrandt topology", result.stdout)
        self.assertFalse(self.dnf_log.exists())

    def test_unfixed_candidate_is_rejected_before_driver_replacement(self):
        self.default_repoquery()
        env = self.base_env("dnf")
        env["FAKE_CANDIDATE_UNFIXED"] = "1"
        before64 = self.driver64.read_text()
        before32 = self.driver32.read_text()
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("upstream-fixed", combined)
        self.assertEqual(self.driver64.read_text(), before64)
        self.assertEqual(self.driver32.read_text(), before32)
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.dnf_log.read_text().count(" swap "))
        self.assertFalse(self.legacy_payload.exists() is False)
        self.assertTrue((self.legacy_backup / "libvulkan_radeon.so.stock").exists())
        for override in self.overrides:
            self.assertTrue(override.exists())

    def test_no_fixed_candidate_available_fails_with_guidance(self):
        self.write_repoquery([])
        env = self.base_env("dnf")
        before64 = self.driver64.read_text()
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("no fixed distribution radv candidate", combined.lower())
        self.assertIn("no mesa source-build fallback", combined.lower())
        self.assertEqual(self.driver64.read_text(), before64)
        self.assertFalse(self.manifest.exists())
        self.assertTrue(self.legacy_backup.exists())

    def test_mismatched_i686_candidate_build_version_is_rejected(self):
        self.write_repoquery([
            (
                "mesa-vulkan-drivers-git",
                "x86_64",
                "mesa-vulkan-drivers-git 27.0.0-5.git.20261209.d3d6efe.fc44 x86_64",
            ),
            (
                "mesa-vulkan-drivers-git",
                "i686",
                "mesa-vulkan-drivers-git 27.0.0-6.git.20261210.aaaaaaaa.fc44 i686",
            ),
        ])
        env = self.base_env("dnf")
        before64 = self.driver64.read_text()
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("version mismatch", combined)
        self.assertEqual(self.driver64.read_text(), before64)
        self.assertEqual(self.driver32.read_text(), "old 32-bit stock driver\n")
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.dnf_log.read_text().count(" swap "))

    def test_absent_32_bit_driver_provisions_only_installed_architecture(self):
        self.driver32.unlink()
        self.default_repoquery()
        env = self.base_env("dnf")
        env.pop("FAKE_DRIVER_32", None)
        env["TM2119_RADV_DRIVER_PATHS"] = str(self.driver64)
        result = self.run_provision(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = self.manifest.read_text().splitlines()
        self.assertEqual(len(manifest), 1)
        self.assertTrue(manifest[0].startswith(f"{self.driver64}\t"))
        self.assertEqual(self.driver64.read_text(), self.candidate64.read_text())
        # Only the 64-bit repo candidate and package artifact were resolved.
        repoquery = self.dnf_log.read_text()
        self.assertNotIn("--arch i686", repoquery)
        self.assertIn("swap -y mesa-vulkan-drivers-git-freeworld mesa-vulkan-drivers-git", repoquery)

    def test_partial_post_provision_failure_preserves_legacy_state(self):
        self.default_repoquery()
        env = self.base_env("dnf")
        env["FAKE_DNF_PARTIAL"] = "1"
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("post-provision verification failed", combined)
        self.assertIn(str(self.driver32), combined)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(
            (self.legacy_backup / "libvulkan_radeon.so.stock").read_text(),
            "pre-fix legacy backup\n",
        )
        self.assertTrue((self.legacy_payload / "libvulkan_radeon.so").exists())
        for override in self.overrides:
            self.assertTrue(override.exists())

    def test_package_manager_failure_preserves_recovery_state(self):
        self.default_repoquery()
        env = self.base_env("dnf")
        env["FAKE_DNF_FAIL"] = "1"
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("package swap failed", combined)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(self.driver64.read_text(), "old 64-bit stock driver\n")
        self.assertTrue((self.legacy_backup / "libvulkan_radeon.so.stock").exists())
        self.assertTrue((self.legacy_payload / "libvulkan_radeon.so").exists())

    def test_missing_provider_owner_package_fails_without_changes(self):
        _write_executable(self.bin / "rpm", "#!/bin/sh\nexit 1\n")
        self.default_repoquery()
        env = self.base_env("dnf")
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("could not determine the package owning", combined)
        self.assertEqual(self.driver64.read_text(), "old 64-bit stock driver\n")
        self.assertFalse(self.manifest.exists())

    def test_debian_apt_provisioning_uses_only_upgrade_and_records_hashes(self):
        self.default_repoquery()
        env = self.base_env("apt")
        env["FAKE_RPM_ARTIFACT_64"] = ""  # not used by apt
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, combined)
        apt_log = self.apt_log.read_text()
        self.assertIn("dpkg -S", self.dpkg_log.read_text())
        self.assertIn("apt-cache policy mesa-vulkan-drivers:amd64", apt_log)
        self.assertIn("apt-cache policy mesa-vulkan-drivers:i386", apt_log)
        self.assertIn(
            "apt-get install -y --only-upgrade mesa-vulkan-drivers:amd64", apt_log
        )
        self.assertIn(
            "apt-get install -y --only-upgrade mesa-vulkan-drivers:i386", apt_log
        )
        self.assertNotIn("apt-get upgrade", apt_log)
        self.assertEqual(self.driver64.read_text(), self.candidate64.read_text())
        self.assertEqual(self.driver32.read_text(), self.candidate32.read_text())
        self.assertIn(f"{self.driver64}\t{_sha256(self.candidate64)}", self.manifest.read_text())
        self.assertIn(f"{self.driver32}\t{_sha256(self.candidate32)}", self.manifest.read_text())

    def test_debian_missing_candidate_fails_before_replacement(self):
        env = self.base_env("apt")
        env["FAKE_APT_NO_CANDIDATE"] = "1"
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, combined)
        self.assertIn("no fixed distribution radv candidate", combined.lower())
        self.assertEqual(self.driver64.read_text(), "old 64-bit stock driver\n")
        self.assertFalse(self.manifest.exists())

    def test_arch_pacman_provisioning_and_provider_detection(self):
        env = self.base_env("pacman")
        result = self.run_provision(env)
        combined = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, combined)
        pacman_log = self.pacman_log.read_text()
        self.assertIn(f"pacman -Qoq {self.driver64}", pacman_log)
        self.assertIn(f"pacman -Qoq {self.driver32}", pacman_log)
        self.assertIn("pacman -Si vulkan-radeon", pacman_log)
        self.assertIn("pacman -Si lib32-vulkan-radeon", pacman_log)
        self.assertIn("pacman -S --noconfirm --needed vulkan-radeon", pacman_log)
        self.assertIn("pacman -S --noconfirm --needed lib32-vulkan-radeon", pacman_log)
        self.assertEqual(self.driver64.read_text(), self.candidate64.read_text())
        self.assertEqual(self.driver32.read_text(), self.candidate32.read_text())
        self.assertIn(f"{self.driver64}\t{_sha256(self.candidate64)}", self.manifest.read_text())

    def test_fixed_driver_migration_provisions_then_retires_legacy_artifacts(self):
        """Live-style legacy layout: patched driver, old backup, no manifest."""
        self.driver64.write_text("legacy patched 64-bit driver\n")
        self.driver32.write_text("legacy patched 32-bit driver\n")
        legacy_payload64 = self.legacy_payload / "libvulkan_radeon.so"
        legacy_payload64.write_text("legacy patched 64-bit driver\n")
        legacy_payload32 = self.legacy_payload / "i686/libvulkan_radeon.so"
        legacy_payload32.parent.mkdir(parents=True)
        legacy_payload32.write_text("legacy patched 32-bit driver\n")
        self.default_repoquery()
        env = self.base_env("dnf")
        env["FAKE_ACTIVE_GPU_MODE"] = "unfixed"
        env["FAKE_DRIVER_64"] = str(self.driver64)
        env["FAKE_DRIVER_32"] = str(self.driver32)

        provision = self.run_provision(env)
        self.assertEqual(provision.returncode, 0, provision.stdout + provision.stderr)
        self.assertEqual(self.driver64.read_text(), self.candidate64.read_text())
        self.assertEqual(self.driver32.read_text(), self.candidate32.read_text())
        self.assertIn(f"{self.driver64}\t{_sha256(self.candidate64)}", self.manifest.read_text())

        # Now the fixed driver is active; fix verifies per path and retires the
        # old payload, pre-fix backup, legacy manifest, and override files.
        env["FAKE_ACTIVE_GPU_MODE"] = "fixed"
        fix = subprocess.run(
            ["/bin/bash", str(CU_FIX), "fix"], env=env, text=True, capture_output=True
        )
        combined = fix.stdout + fix.stderr
        self.assertEqual(fix.returncode, 0, combined)
        self.assertIn("upstream-fixed", combined)
        self.assertEqual(self.driver64.read_text(), self.candidate64.read_text())
        self.assertEqual(self.driver32.read_text(), self.candidate32.read_text())
        self.assertFalse(self.legacy_payload.exists())
        self.assertFalse(self.legacy_backup.exists())
        for override in self.overrides:
            self.assertFalse(override.exists(), override)
        # The fixed-driver manifest stays valid for subsequent checks.
        check = subprocess.run(
            ["/bin/bash", str(CU_FIX), "check"], env=env, text=True, capture_output=True
        )
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("upstream-fixed", check.stdout)

    def test_provisioning_is_independent_of_temp_root_containing_32_and_i686(self):
        for manager in ("dnf", "apt", "pacman"):
            with self.subTest(manager=manager):
                self._create_harness(tempfile.TemporaryDirectory(
                    prefix=f"tm2119_audit_32_i686_{manager}_"
                ))
                self.assertIn("32", str(self.root))
                self.assertIn("i686", str(self.root))
                if manager == "dnf":
                    self.default_repoquery()
                env = self.base_env(manager)
                if manager == "dnf":
                    env["FAKE_FIXED_FIXTURE"] = str(FIXTURE_27)
                result = self.run_provision(env)
                combined = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, combined)
                self.assertEqual(
                    self.driver64.read_text(), self.candidate64.read_text()
                )
                self.assertEqual(
                    self.driver32.read_text(), self.candidate32.read_text()
                )
                manifest = self.manifest.read_text()
                self.assertIn(
                    f"{self.driver64}\t{_sha256(self.candidate64)}", manifest
                )
                self.assertIn(
                    f"{self.driver32}\t{_sha256(self.candidate32)}", manifest
                )


if __name__ == "__main__":
    unittest.main()
