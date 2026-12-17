# Tasks

## 1. DKMS packaging and install-time provisioning

- [ ] 1.1 Add `acpi-call/dkms.conf` using a unique DKMS package name (`tm2119_acpi_call`, version `1.2.2`), `BUILT_MODULE_NAME[0]="acpi_call"`, required `DEST_MODULE_LOCATION[0]="/extra"`, `MAKE="KDIR=/lib/modules/${kernelver}/build make"`, and `AUTOINSTALL="yes"` with no `CLEAN` directive; verify `dkms` accepts the configuration in a temporary source tree and the current-kernel sandbox build produces `acpi_call.ko`.
- [ ] 1.2 Update or remove the stale `acpi-call/Makefile` DKMS helper targets (`dkms.conf`, `dkms-add`, `dkms-build`, `dkms-install`, `dkms-remove`, `dev`) so they reference the committed `dkms.conf` and `tm2119_acpi_call/1.2.2`, not missing `dkms.conf.in`/`VERSION` files; verify with a test or target inspection that no stale DKMS package name or missing prerequisite remains.
- [ ] 1.3 Extend `scripts/common.sh` runtime dependency installation to install `dkms`, exact headers for the running kernel, and the matching meta-package: Fedora/Nobara installs both `kernel-devel-$kernel` and `kernel-devel-matched` and verifies `/lib/modules/$(uname -r)/build`; Arch uses the matching `linux*-headers`; Debian/Ubuntu installs exact `linux-headers-$kernel` and probes a meta-package name before including it in `apt-get install`; verify package-manager command selection and existence probing with stubbed `dnf`/`pacman`/`apt-get` tests.
- [ ] 1.4 Add install-time detection of an existing managed `acpi_call` provider (DKMS or akmods) and skip duplicate registration when one exists, while still installing the bundled source to `/usr/src/tm2119_acpi_call-1.2.2/` for recovery and protecting provider-owned module paths from legacy cleanup; verify with tests covering no provider, existing DKMS provider, existing akmods provider, and legacy manual module cases.
- [ ] 1.5 Update `install.sh` to scan for recorded and unrecorded legacy `/lib/modules/*/extra/acpi_call.ko` files plus `/usr/local/lib/tm2119-power/acpi_call.ko`, remove non-provider-owned legacy files for the running kernel **before** DKMS installation, register/build/install the utility's DKMS module otherwise, avoid deleting the DKMS destination after install, and migrate legacy copy only after provisioning succeeds; verify with install tests including Fedora `/extra` destination collision and migration cases.
- [ ] 1.6 Detect Secure Boot during install; when enabled and the generated signing key is not enrolled, do not abort the required load check, report concrete `mokutil --import` enrollment and reboot instructions, and verify the warning and non-blocking path with tests.
- [ ] 1.7 Update `README.md` installation, kernel-update, Secure Boot, and manual-recovery documentation to describe automatic provisioning and header requirements; verify documented commands and installed paths match the implemented helper and scripts.

## 2. Service-start self-healing and runtime integration

- [ ] 2.1 Add a root provisioning helper (installed under `/usr/local/bin`) that checks `/proc/acpi/call`, tries `modprobe acpi_call`, then performs a scoped `dkms build -m tm2119_acpi_call -v 1.2.2 -k $(uname -r)` and loads the resulting module without calling `dkms install`/unscoped `autoinstall`, then compiles the installed bundled source directly against `/lib/modules/$(uname -r)/build` into a per-kernel runtime directory when headers exist; verify fast paths, scoped DKMS path, direct-compile path, missing-header failure, signature/MOK failure messaging, and no-package-manager/no-initramfs-regeneration behavior with stubbed command tests.
- [ ] 2.2 Wire the helper into `systemd/tm2119-power-profile.service` as `ExecStartPre` before the RADV fix and update `power/tm2119_power/system.py` to stop relying on the legacy fallback `acpi_call.ko` path while preserving configfs SSDT loading; verify service ordering, helper failure behavior, and fallback tests.
- [ ] 2.3 Update `README.md` service-start, kernel-update, and troubleshooting sections to explain automatic recovery, scoped rebuild behavior, and the header requirement; verify documentation references match installed paths and service behavior.

## 3. Uninstall, migration, and cleanup

- [ ] 3.1 Update `uninstall.sh` to remove only the utility's DKMS registration (`tm2119_acpi_call/1.2.2`) and source/build artifacts, remove the provisioning helper, remove every recorded legacy `acpi_call.ko` path and fallback copy, leave reused provider module files intact, and retain configfs `aml`/table directory cleanup; verify with uninstall tests including missing-DKMS tolerance and reused-provider cases.
- [ ] 3.2 Preserve recovery state when DKMS removal or legacy module cleanup fails: report the failure, exit non-zero, and retain recorded legacy module paths, bundled source, and helper needed for retry rather than deleting them silently; verify failure-path tests.
- [ ] 3.3 Ensure reinstall/uninstall idempotence when legacy modules are already absent, DKMS is already registered, or an existing managed provider is reused; verify repeat-install and repeat-uninstall tests.

## 4. Integration verification

- [ ] 4.1 Run targeted install/service/uninstall tests plus the project test suite (`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests`) and verify OpenSpec validation (`openspec validate automatic-acpi-call-module --strict`) passes after all edits.
- [ ] 4.2 Verify no documented workflow requires manually building `acpi_call.ko` or manually loading the runtime ACPI table, including after a simulated kernel update path using the installed DKMS/service recovery flow; confirm the result is recorded in a test or documented verification step.

## Workflow follow-up

- Archive the change after implementation and verification satisfy the project's review requirements.
- Verify the archived specs preserve the automatic `acpi_call` provisioning contract.
