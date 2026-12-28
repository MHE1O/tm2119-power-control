# Install/uninstall sequence and installed state

This page maps repository sources to installed paths and documents the
install/uninstall/migration sequence and state files. It reflects `install.sh`,
`uninstall.sh`, `power/tm2119_power/migration.py`, `systemd/tm2119-power-profile.service`,
and the helper scripts. For preflight and rollback steps, see
[`../maintenance/rollout-and-rollback.md`](../maintenance/rollout-and-rollback.md).

## Install sequence

`install.sh` re-executes itself under `sudo` when not root, sources
`scripts/common.sh`, and then:

1. Checks `/sys/class/dmi/id/board_name` is `TM2119` or `XMCC2119`.
2. Installs runtime dependencies (including the package providing
   `glib-compile-schemas`: `glib2` on pacman/dnf and `libglib2.0-bin` on apt) and
   kernel headers for the running kernel plus the kernel-header meta-package, and
   verifies `/lib/modules/$(uname -r)/build`.
3. Runs `scripts/build-install-power-profiles-daemon.sh --install-deps`, which
   clones/checks out PPD `1a151ccd8bb42c050960f65ca3dee31effde6b36` under
   `.build/power-profiles-daemon`, applies the TM2119 patch, builds it, and installs
   `/usr/local/libexec/power-profiles-daemon-tm2119`.
4. Runs `scripts/provision-fixed-radv.sh`: inspects installed RADV driver paths,
   sandbox-verifies fixed distribution candidate packages for every installed
   architecture, installs/swaps them, and records per-path verified hashes in
   `/var/lib/tm2119-power/fixed-radv.manifest`.
5. Compiles `acpi/tm2119-runtime.dsl` to `.build/tm2119-runtime.aml` and creates the
   installation directories (`/usr/local/lib/tm2119-power`, `/usr/local/share/tm2119`,
   `/usr/local/libexec`, `/usr/local/bin`, `/usr/src`, PPD drop-in directory,
   `/var/lib/tm2119-power`, `/etc/tm2119-power`, `/run/tm2119-power`, D-Bus/polkit
   directories).
6. Replaces the Python package under `/usr/local/lib/tm2119-power/tm2119_power/`,
   installs the canonical Optimizulina detector copy at
   `/usr/local/lib/tm2119-power/optimizulina.py`, installs shared distro/package
   helpers at `/usr/local/lib/tm2119-power/common.sh`, and installs the AML, CLI,
   `tm2119-acpi-provision`, and `tm2119-cu-fix`.
7. Runs `/usr/local/bin/tm2119-cu-fix fix` (with `VK_ICD_FILENAMES`/`VK_DRIVER_FILES`
   unset) to verify every installed RADV path, refresh verified fixed-driver hashes in
   `/var/lib/tm2119-power/fixed-radv.manifest`, and retire legacy artifacts. This
   direct installer invocation remains fatal on failure; the installed service's
   pre-start RADV hook is non-fatal (see below).
8. Installs the modules-load file, service unit, PPD drop-in, D-Bus policy, polkit
   action, desktop-user-scoped polkit rule (substituting the desktop user), and
   records the desktop username in `/etc/tm2119-power/desktop-user`.
9. Installs the bundled `acpi_call` source into `/usr/src/tm2119_acpi_call-1.2.2/`.
   It reuses an existing managed DKMS or akmods `acpi_call` provider when present;
   otherwise it migrates/removes non-provider legacy `/lib/modules/*/extra/acpi_call.ko`
   files, records their paths for uninstall, and registers/builds/installs
   `tm2119_acpi_call/1.2.2` with DKMS for the running kernel. The old
   `/usr/local/lib/tm2119-power/acpi_call.ko` fallback is removed after automatic
   provisioning succeeds.
10. Loads `acpi_call` (or warns with MOK enrollment instructions under Secure Boot),
    loads `acpi_configfs`, reloads systemd, restarts the patched PPD and the system
    bus, and runs `python3 -m tm2119_power.migration install`.
11. Installs/updates the `xiaomi-power-osd@mhe10` extension as the desktop user
    (OSD/sensor `ShowProfile`/`ShowWarning`/`GetFocusedWindowState`, top-bar
    `indicator.js`/`stylesheet.css`, compiled extension-local placement schema, and
    `prefs.js`), staging in a temporary sibling directory and compiling the schema
    before swapping; failure preserves the previous extension and is non-fatal to
    `install.sh`. It enables the extension, probes `GetFocusedWindowState` and
    `GetUiVersion` to warn when a logout/login is needed, then re-enables and
    restarts `tm2119-power-profile.service`, waits for `org.tm2119.PowerPolicy`
    ownership, and reports service state and the current PPD profile.

## Migration install/uninstall

`migration.py` records original conflict state once in
`/var/lib/tm2119-power/conflict-state.json` (`falcond`, `auto_power_profile`,
`gsd_low_battery`, `amdgpu_dpm`). On install it stops/disables/masks `falcond.service`
when present, migrates supported `auto-power-profile@dmy3k.github.io` settings into a
new policy config only when none exists, disables the old extension while keeping it
installed, sets the desktop user's `power-saver-profile-on-low-battery` to `false`,
and configures PPD `amdgpu_dpm` according to recorded state and policy/toggle.

On uninstall it restores saved side effects from
`/var/lib/tm2119-power/runtime-state.json` — including saved fullscreen fractional-scaling
state — (even when the service is already stopped),
unmasks/re-enables/starts `falcond.service` as recorded, re-enables the old extension
when it was enabled, restores the GSD low-battery setting, restores PPD `amdgpu_dpm`
(including resetting a forced-low GPU DPM level when disabling), and then removes
`/etc/tm2119-power/policy.conf` and the saved runtime/conflict state only if every
restoration succeeded. Missing recorded items are tolerated; restoration failures
keep the saved state and policy config for retry.

## Uninstall sequence

`uninstall.sh` re-executes under `sudo`, resolves the desktop user from
`/etc/tm2119-power/desktop-user` (preferred) or `SUDO_USER`/`logname`, and snapshots
`/etc/tm2119-power` and the runtime/conflict state files in a temporary directory
for restoration if a later step fails. It then:

1. Runs `/usr/local/bin/tm2119-cu-fix restore` to roll back legacy patched drivers by
   hash while leaving verified fixed drivers untouched; a missing helper with legacy
   driver/backup state is reported as a failure.
2. Stops `tm2119-power-profile.service` so its SIGTERM handler releases holds and
   inhibitions and restores side effects.
3. Runs `migration.py uninstall` (restores conflicts and side effects, removes policy
   and runtime/conflict state if restoration succeeded; includes fullscreen scaling).
4. Removes the utility's own DKMS registration `tm2119_acpi_call/1.2.2` if present;
   removes recorded legacy `acpi_call.ko` paths (leaving another managed provider's
   files intact) and runs `depmod` for their kernels. DKMS/legacy cleanup failures set
   the failure flag and preserve recovery state.
5. Disables the service and removes the installed integration files: service unit,
   PPD drop-in, D-Bus policy, polkit action, polkit rule, xray drop-in (and empty
   directory), PPD binary, CLI, modules-load file, and `/usr/local/share/tm2119`.
6. If no restoration/cleanup step failed, removes legacy RADV override files, the
   policy/runtime directories, legacy RADV payload/backup state, the fallback
   `acpi_call.ko`, `/usr/local/lib/tm2119-power`, `tm2119-cu-fix`,
   `tm2119-acpi-provision`, `/usr/src/tm2119_acpi_call-1.2.2`,
   `/var/lib/dkms/tm2119_acpi_call/1.2.2`, and `/var/lib/tm2119-power`.
   Otherwise, the snapshot restores any policy/state files migration removed.
7. Removes `/sys/kernel/config/acpi/table/tm2119/aml` and the table directory when
   present and safe.
8. Disables the OSD extension and removes the extension directory for the desktop
   user, reloads systemd, restarts the stock `power-profiles-daemon.service`, and
   exits non-zero if any restoration/cleanup failed.

Removing install-system files happens even when a restoration step failed; recovery
state, policy config, bundled source, helpers, and RADV backup remain available for a
retry. A repeated uninstall is idempotent and tolerates already-absent items.

## Repository-to-installed path map

| Repository source | Installed location | Notes |
| --- | --- | --- |
| `power/tm2119_power/*.py` | `/usr/local/lib/tm2119-power/tm2119_power/*.py` | Directory replaced on install; removed on successful uninstall |
| `power/optimizulina.py` | `/usr/local/lib/tm2119-power/optimizulina.py` | Canonical shared Optimizulina detector; standard library only; removed with `/usr/local/lib/tm2119-power` on successful uninstall |
| `scripts/tm2119-power-profile` | `/usr/local/bin/tm2119-power-profile` | CLI wrapper |
| `scripts/common.sh` | `/usr/local/lib/tm2119-power/common.sh` | Shared distro, desktop-user, package ownership/identity/integrity, DKMS, and `acpi_call` provider helpers |
| `scripts/tm2119-acpi-provision.sh` | `/usr/local/bin/tm2119-acpi-provision` | Service-start ACPI helper |
| `scripts/tm2119-cu-fix.sh` | `/usr/local/bin/tm2119-cu-fix` | RADV helper; sources the installed shared `common.sh` |
| `systemd/tm2119-power-profile.service` | `/etc/systemd/system/tm2119-power-profile.service` | Unit; `tm2119-cu-fix fix` pre-start hook runs non-fatal (`-` prefix) so RADV failures are journaled without blocking the daemon |
| `systemd/power-profiles-daemon.tm2119.conf` | `/etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf` | PPD drop-in |
| `systemd/org.tm2119.PowerPolicy.conf` | `/etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf` | System bus policy |
| `systemd/org.tm2119.power-policy.policy` | `/usr/share/polkit-1/actions/org.tm2119.power-policy.policy` | Polkit action |
| `systemd/50-tm2119-power-policy.rules.in` | `/etc/polkit-1/rules.d/50-tm2119-power-policy.rules` | `@DESKTOP_USER@` substituted |
| `modules-load/tm2119-power.conf` | `/etc/modules-load.d/tm2119-power.conf` | Loads `acpi_call`/`acpi_configfs` at boot |
| `acpi/tm2119-runtime.dsl` | compiled `.build/tm2119-runtime.aml` then `/usr/local/share/tm2119/tm2119-runtime.aml` | `.build` is gitignored |
| `acpi-call/{acpi_call.c,Makefile,dkms.conf}` | `/usr/src/tm2119_acpi_call-1.2.2/` | DKMS source; DKMS artifacts under `/var/lib/dkms/tm2119_acpi_call/1.2.2` |
| `patches/power-profiles-daemon-tm2119.patch` + `scripts/build-install-power-profiles-daemon.sh` | `/usr/local/libexec/power-profiles-daemon-tm2119` | Built from pinned PPD source in `.build/power-profiles-daemon` |
| `gnome-extension/xiaomi-power-osd@mhe10/*` | `~/.local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10/` | Desktop user; copied to a staged sibling with `schemas/` compiled via `glib-compile-schemas`, then swapped into place by `scripts/install-power-osd.sh`; includes top-bar `indicator.js`, scoped `stylesheet.css`, and compiled placement schema |
| (runtime) | `/etc/tm2119-power/policy.conf`, `/etc/tm2119-power/desktop-user` | Created by install/migration |
| (runtime) | `/var/lib/tm2119-power/` state files and manifest | See state table below |
| `dmem-priority/*` + `power/optimizulina.py` | `/usr/local/sbin/dmem-priority`, `/usr/local/lib/dmem-priority/optimizulina.py`, `/etc/systemd/system/dmem-priority.service`, `/etc/dmem-priority.conf` | Only via `dmem-priority/install.sh`; self-contained detector copy; root installers never manage it |

`tools/measure-power.sh` is developer tooling and is not installed.

## State and recovery files

| Path | Owner | Lifecycle |
| --- | --- | --- |
| `/etc/tm2119-power/policy.conf` | daemon / migration | Defaults or migrated config created on first install; preserved on reinstall; removed on successful uninstall |
| `/etc/tm2119-power/desktop-user` | `install.sh` | Recorded desktop username; removed with `/etc/tm2119-power` on successful uninstall |
| `/run/tm2119-power/state.json` | daemon | Live policy snapshot for `status`; temporary selections/low-battery state; removed with `/run/tm2119-power` on uninstall |
| `/run/tm2119-power/acpi-call/<kernel>/` | `tm2119-acpi-provision` | Ephemeral direct-build output; removed on uninstall/reboot |
| `/var/lib/tm2119-power/conflict-state.json` | migration | Recorded once; restored and removed after successful uninstall |
| `/var/lib/tm2119-power/runtime-state.json` | daemon / side effects | Saved side-effect originals and state (including `fullscreen_scaling` prior scale); restored and removed after successful uninstall |
| `/var/lib/tm2119-power/acpi-call-modules` (legacy `acpi-call-module`) | `install.sh` / `uninstall.sh` | Recorded legacy module paths when found; removed with state dir on successful uninstall |
| `/var/lib/tm2119-power/fixed-radv.manifest` | `provision-fixed-radv.sh` / `tm2119-cu-fix` | Per-path verified fixed SHA-256 hashes; overwritten by provisioning and atomically refreshed by `fix` after Mesa updates (including package-sibling verification); read-only for `check`/`restore`; removed with state dir on successful uninstall |
| `/var/lib/tm2119-power/backup/` (incl. legacy `tm2119-cu-fix.manifest`) | `tm2119-cu-fix` | Legacy pre-fix stock backups/patched hashes; retired after every path is verified fixed or on uninstall |
| `/usr/local/lib/tm2119-power/mesa/` | legacy RADV payload | Retired after every path is verified fixed or on uninstall |
| `/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json` | legacy RADV overrides | Retired after every path is verified fixed or on uninstall |
| `/usr/local/lib/tm2119-power/acpi_call.ko` | legacy fallback | Removed after automatic provisioning succeeds or on uninstall |
| `/lib/modules/*/extra/acpi_call.ko` | legacy modules | Recorded and removed if not owned by another managed provider |
| `/var/lib/dkms/tm2119_acpi_call/1.2.2` | DKMS | Utility's own registration/build tree; removed via `dkms remove` and final cleanup |
| `/var/lib/power-profiles-daemon/state.ini` | PPD | PPD-owned; migration persists the `amdgpu_dpm` action flag here |
| `/etc/systemd/system/falcond.service` | migration | Mask symlink created when falcond exists; unmasked on uninstall |
| `/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf` | xray side effect | Battery drop-in; removed when not needed and on uninstall; base timer untouched |
| `/sys/kernel/config/acpi/table/tm2119/aml` | system/service | Runtime configfs table; uninstall removes `aml` then the table directory when safe |
| `~/.local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10/` | `install-power-osd.sh` / `uninstall.sh` | OSD, sensor, top-bar UI, prefs, and compiled GSettings schema files; compiled in staging and swapped on install (previous extension preserved on failure), removed on uninstall; placement values remain in desktop-user dconf |
| `/usr/local/sbin/dmem-priority`, `/usr/local/lib/dmem-priority/optimizulina.py`, `/etc/systemd/system/dmem-priority.service`, `/etc/dmem-priority.conf` | `dmem-priority/{install,uninstall}.sh` | Separate component; root power-control installers never touch these; detector copy removed with the component |

The `dmem` component keeps no runtime state files beyond those installed artifacts;
`dmem.min`/`dmem.low` values live on game scopes in `/sys/fs/cgroup` and are cleared
when a scope leaves the Optimizulina game set (and at startup for stale region
protection) or on reboot.
