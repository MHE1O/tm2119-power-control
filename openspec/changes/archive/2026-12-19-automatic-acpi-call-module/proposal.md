# Proposal

## Why

`acpi_call` is required for the userspace service to invoke the TM2119 runtime SSDT methods, but the current installer compiles and copies a kernel-specific module only for the running kernel. After a kernel update, `/proc/acpi/call` is unavailable until the user manually reruns `./install.sh`, leaving the power-profile service unable to apply hardware profiles or read EC state. Kernel revisions change often enough that the utility should provision this module automatically without any manual ACPI build step.

## What Changes

- Register the bundled `acpi_call` source with DKMS so distribution kernel-update hooks rebuild it automatically for newly installed kernels, while preserving support for Fedora/Nobara, Debian/Ubuntu, and Arch Linux.
- Install `dkms`, exact headers for the running kernel, and each distribution's kernel-header meta-package during installation so the current build works and future kernels receive matching headers without manual intervention.
- Add a boot/service-start provisioning helper that ensures `/proc/acpi/call` exists before the daemon starts: it tries an already available module, then a scoped DKMS build for the utility's module, then a direct build from the installed source when kernel headers exist, and fails with an actionable journal message if headers are missing. It never invokes a package manager from boot and avoids unscoped DKMS transactions that can regenerate initramfs.
- Migrate and remove legacy manually installed `acpi_call.ko` files and fallback copies without deleting provider-managed or DKMS destination files; keep the bundled source installed even when an existing managed provider is reused.
- Preserve the existing configfs SSDT loading, runtime ACPI method usage, and configfs table cleanup on uninstall.
- Replace manual per-kernel module build/copy assumptions in install and uninstall flows, retaining recorded legacy module paths until cleanup succeeds for retry safety.
- Update stale `acpi-call/Makefile` DKMS helper targets to use the committed DKMS configuration and unique package name.

## Capabilities

### New Capabilities

None.

### Modified Capabilities
- `power-policy-installation`: replaces the manual kernel-specific `acpi_call.ko` build/fallback requirement with automatic DKMS provisioning across kernel updates, boot-time recovery without package-manager calls, and DKMS/legacy cleanup on uninstall.

## Impact

Affected: `acpi-call/` (add DKMS metadata and clean up Makefile DKMS targets), `scripts/common.sh`, `install.sh`, `uninstall.sh`, `systemd/tm2119-power-profile.service`, a new provisioning helper, `power/tm2119_power/system.py` fallback loading, installation tests, and `README.md`.

Dependencies: `dkms` and kernel-header meta-packages on supported distributions. No changes to PPD, RADV, policy behavior, ACPI SSDT content, or D-Bus/polkit behavior.
