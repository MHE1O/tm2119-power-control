# Design

## Context

The daemon needs `/proc/acpi/call` from the out-of-tree `acpi_call` module to invoke the TM2119 runtime SSDT (`\APPL`, `\GETM`, `\ADPT`, `\GPTI`). Linux has no in-tree equivalent for arbitrary userspace ACPI method evaluation, so avoiding the module is not viable. Today `install.sh` builds `acpi_call.ko` against the running kernel and copies it to `/lib/modules/<kernel>/extra/acpi_call.ko` plus `/usr/local/lib/tm2119-power/acpi_call.ko`; `tm2119-power-profile.service` and `python ensure_acpi()` rely on those files. After a kernel update they do not match the new kernel and the service fails until `install.sh` is rerun.

The bundled `acpi-call/acpi_call.c` and `Makefile` match the maintained `nix-community/acpi_call` master. Its upstream `dkms.conf.in` uses `MAKE="KDIR=/lib/modules/${kernelver}/build make"` and omits `CLEAN`; upstream removed `CLEAN` because it caused Fedora DKMS autoinstall to build against the running kernel rather than the target kernel. DKMS 3.4.4 requires `DEST_MODULE_LOCATION`, and on Fedora/Nobara DKMS installs modules under `/extra`, which is the same path used by legacy manually copied modules. The host also has unrecorded legacy modules for older kernels (`/lib/modules/7.3.1-202.../extra/acpi_call.ko`, `/lib/modules/7.3.4-202.../extra/acpi_call.ko`) while the state file records only `/lib/modules/7.3.6-200.../extra/acpi_call.ko`.

On this workstation, `dkms` and `kernel-devel-matched` are installed, and Fedora/Nobara's `/usr/lib/kernel/install.d/40-dkms.install` invokes `dkms kernel_postinst` for each new kernel. Arch's `dkms` package provides alpm hooks, and Debian/Ubuntu's `dkms` package provides kernel postinst/prerm hooks. Nobara's `/etc/dkms/framework.conf` also sets `post_transaction="dracut --regenerate-all --force"`, so DKMS `install`/successful `autoinstall` actions run synchronous initramfs regeneration.

## Goals / Non-Goals

**Goals:**
- Provision a matching `acpi_call` module automatically at install and after every kernel update on Fedora/Nobara, Debian/Ubuntu, and Arch Linux.
- Keep the ACPI SSDT and configfs table lifecycle unchanged; no manual ACPI build step should be needed after installation.
- Ensure service start recovers from a missing module without invoking a package manager and without unscoped DKMS work.
- Leave a clean migration and uninstall path for current and older manually installed module artifacts.

**Non-Goals:**
- Removing or replacing `acpi_call` with an in-kernel or raw-EC implementation.
- Changing the runtime SSDT, PPD patch, RADV patch, policy behavior, or D-Bus/polkit integration.
- Automatic interactive MOK enrollment; Secure Boot key approval still requires the user at reboot.
- Automatically installing packages from the boot-time helper.

## Decisions

### Use DKMS as the primary rebuild mechanism

Register the bundled source as a DKMS module so the distribution's existing kernel hooks rebuild it when a new kernel is installed.

- Use a unique DKMS package name `tm2119_acpi_call` (version `1.2.2`) while the built module remains `acpi_call.ko`, avoiding collisions with a pre-existing distro `acpi_call-dkms` registration.
- Commit `acpi-call/dkms.conf` with the upstream recipe shape plus the required destination directive: `MAKE="KDIR=/lib/modules/${kernelver}/build make"`, `BUILT_MODULE_NAME[0]="acpi_call"`, `DEST_MODULE_LOCATION[0]="/extra"`, and `AUTOINSTALL="yes"`, with no `CLEAN` directive. Update or remove the stale `Makefile` `dkms.conf`/`dkms-build`/`dkms-install`/`dkms-remove`/`dev` targets so they use the committed `dkms.conf` and `tm2119_acpi_call/1.2.2` rather than nonexistent `dkms.conf.in`/`VERSION` files.
- If an existing managed `acpi_call` provider (DKMS or akmods) is already installed and covers future kernels, reuse it instead of registering a duplicate. Always install the bundled source under `/usr/src/tm2119_acpi_call-1.2.2/` even when reusing a provider, so the boot helper still has a direct-compile fallback.
- Never delete a reused provider's or the new DKMS module's destination file while cleaning legacy paths. On Fedora both the legacy module and DKMS destination are `/extra/acpi_call.ko`: migrate legacy files before DKMS install, and exclude provider/DKMS-owned destination paths from later legacy cleanup.

Alternative considered: a custom systemd/udev build service only. Rejected as the primary mechanism because rebuilding after reboot wastes time and depends on headers already being present after the update; DKMS hooks build during kernel installation using the distribution's own lifecycle.

### Install build prerequisites and header packages at install time

`install.sh` installs `dkms` plus headers for both the running kernel and future kernel updates:

- Fedora/Nobara: exact `kernel-devel-$(uname -r)` for the running kernel **and** `kernel-devel-matched` so future kernels bring matching headers; verify `/lib/modules/$(uname -r)/build` exists before building.
- Arch: the matching `linux-headers`, `linux-lts-headers`, `linux-zen-headers`, or `linux-hardened-headers` as selected by `uname -r`.
- Debian/Ubuntu: exact `linux-headers-$(uname -r)` plus a meta-package (`linux-headers-amd64`, `linux-headers-generic`, or detected flavour equivalent) only after probing that the package exists; never pass a nonexistent package name to `apt-get install`.

The boot helper never calls `dnf`, `apt`, or `pacman`; package installation belongs to the explicit installer path.

### Service-start provisioning helper is a scoped fallback, not the primary path

Add a root provisioning helper invoked before the daemon starts. It should take these steps in order:

1. `/proc/acpi/call` already exists → success.
2. `modprobe acpi_call` works → success.
3. If the utility's DKMS module `tm2119_acpi_call/1.2.2` is registered and `/lib/modules/$(uname -r)/build` exists, run a scoped build for the running kernel (`dkms build -m tm2119_acpi_call -v 1.2.2 -k "$(uname -r)"`), locate the built `acpi_call.ko`, and `insmod` it. Do **not** run `dkms install` or unscoped `dkms autoinstall`: `install`/`autoinstall` triggers the Nobara `post_transaction` `dracut --regenerate-all --force` synchronously, and autoinstall processes unrelated modules that can fail and delay boot.
4. If DKMS is absent/failed or a reused provider module is missing, compile the installed bundled source directly against `/lib/modules/$(uname -r)/build` into a per-kernel runtime directory (for example `/run/tm2119-power/acpi-call/$(uname -r)`) and `insmod` the result.
5. If headers are absent or both build paths fail, exit non-zero with an actionable journal message naming the missing headers/module and distinguishing a Secure Boot signature/MOK failure from a missing-header failure.

`tm2119-power-profile.service` runs this helper before the policy daemon. `python ensure_acpi()` keeps `modprobe acpi_call` and the configfs table setup, but its old hard-coded fallback insmod path is removed or replaced with a clear failure instructing service startup/repair guidance. The helper must be idempotent and must not run builds when the fast path succeeds.

### Handle legacy modules and provider reuse safely

- Scan installed kernels for unrecorded legacy `/lib/modules/*/extra/acpi_call.ko` files as well as recorded paths and `/usr/local/lib/tm2119-power/acpi_call.ko`.
- Before registering/installing the utility's DKMS module, remove non-provider-owned legacy files for the running kernel so the DKMS-built module at `/extra/acpi_call.ko` is not deleted afterward. For older kernels, remove legacy manual files unless they belong to a reused provider; retain their paths in state only while cleanup is pending/needed for rollback.
- If an existing provider is reused, determine its module path (for example via `modinfo -n acpi_call` / DKMS registration) and protect it from legacy cleanup.
- Never silently leave two providers for the same module name in the same kernel's module path.

### Secure Boot handling

DKMS can sign modules with a generated MOK key (`mok.key`/`mok.pub`), but enrollment requires user action at reboot. Installation should detect Secure Boot; when the module cannot be loaded because the key is not enrolled, installation must not fail outright. It should report concrete `mokutil --import` enrollment instructions and record that a reboot is required. The service helper should report signature/MOK failures distinctly from missing headers.

Alternative considered: requiring fully automatic Secure Boot integration. Rejected because kernel MOK enrollment inherently needs interactive confirmation; the spec only requires clear non-blocking guidance.

### Uninstall and failure preservation

- Stop the service first. Remove only the utility's own DKMS registration (`dkms remove tm2119_acpi_call/1.2.2 --all`), source/build artifacts, helper, fallback copy, and recorded legacy module paths; never remove a reused provider's package-owned module.
- Preserve recorded module paths, bundled source, and cleanup state until DKMS/legacy module cleanup succeeds. If cleanup fails, report the failure, exit non-zero, and retain enough state to retry.
- Keep configfs `aml`/table directory cleanup behavior unchanged.

## Risks / Trade-offs

- **DKMS build can fail on a future kernel API change** unless bundled `acpi_call.c` is kept current → Mitigation: keep the vendored source in sync with maintained upstream and fail service start with an actionable journal message rather than silently running without profiles.
- **Legacy `/extra` path collides with Fedora DKMS destination** → Mitigation: remove non-provider legacy files for the running kernel before DKMS install; never delete DKMS/provider-owned destination paths afterward; scan unrecorded legacy files.
- **Header meta-package may not match the running kernel** → Mitigation: install exact running-kernel headers and verify `/lib/modules/$(uname -r)/build`; install the meta-package for future kernels and probe distro meta-package names before apt install.
- **Synchronous DKMS post-transaction work at boot** → Mitigation: boot helper uses scoped `dkms build` plus `insmod`, or direct source compilation, never `dkms install`/unscoped `autoinstall`; full DKMS installation stays in kernel-update hooks/installer.
- **Duplicate `acpi_call` providers** → Mitigation: detect and reuse managed providers, always install bundled source for fallback, protect provider-owned files, and remove legacy manual duplicates before own registration.
- **Generated module signing under Secure Boot** → Mitigation: non-blocking install with MOK enrollment instructions and distinct service diagnostics.
- **No package manager in boot helper** → If the user updates kernels without the header meta-package, service start fails loudly instead of risking package-manager locks/network during boot.

## Migration Plan

1. Reinstall/update the utility with the new DKMS source, helper, service unit, and install/uninstall logic.
2. Before registering/installing the DKMS module, scan and migrate/remove legacy manually placed modules (including unrecorded `/extra` paths), preserving provider-owned files when reusing an existing provider.
3. DKMS registers and builds the module for the running kernel; legacy paths are not deleted after DKMS install when they equal the DKMS destination.
4. For an already pending kernel update, either register DKMS before installing the kernel (hook builds automatically) or let the post-update install/helper build for the new running kernel.
5. Rollback: stop the service, run `dkms remove tm2119_acpi_call/1.2.2 --all`, restore any legacy module files only if explicitly needed by running the previous installer; uninstall removes DKMS, source, legacy paths, and the configfs table.

## Open Questions

None blocking. Secure Boot enrollment wording and Debian/Ubuntu meta-package discovery can be refined without changing the provisioning design.
