# Installation, updates, and uninstallation

This page is the operator guide for installing, updating, and removing TM2119
Power Control. For the internal sequence, installed-path map, and recovery state,
see [`../architecture/install-and-state.md`](../architecture/install-and-state.md).
For failures during install or use, see [`troubleshooting.md`](troubleshooting.md).

## Prerequisites

- A **Xiaomi Book Pro 14 2022 (TM2119 / XMCC2119)** with a Rembrandt APU.
  The board name is checked against `/sys/class/dmi/id/board_name`; other machines
  are rejected.
- A logged-in GNOME desktop session. Run the installer from that session; it
  requests root privileges with `sudo` when necessary.
- One of the supported distributions and package managers: **Arch Linux**
  (`pacman`), **Fedora / Nobara** (`dnf`), or **Ubuntu / Debian** (`apt-get`).
- An internet connection for package installation, the pinned
  `power-profiles-daemon` source build, and fixed RADV package downloads when an
  installed driver is not already upstream-fixed.
- Matching kernel headers and `dkms` for the running kernel. The installer
  installs them (including the distribution's kernel-header meta-package for
  future kernel updates) and verifies `/lib/modules/$(uname -r)/build`.

## Install

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git && cd tm2119-power-control && ./install.sh
```

The same command applies to Arch Linux, Fedora / Nobara, and Ubuntu / Debian.
The installer:

1. Installs ACPI, Python, Python D-Bus/GLib (`python-dbus`/`python-gobject`,
   `python3-dbus`/`python3-gobject`, or `python3-dbus`/`python3-gi`), PPD, polkit,
   `glib-compile-schemas` (`glib2` on pacman/dnf, `libglib2.0-bin` on apt),
   compiler, `dkms`, exact headers for the running kernel
   (`kernel-devel-$(uname -r)` plus `kernel-devel-matched`, matching
   `linux*-headers`, or `linux-headers-$(uname -r)` plus a probed meta-package), and
   the distribution's kernel-header meta-package.
2. Compiles `acpi/tm2119-runtime.dsl` with `iasl` into `.build/tm2119-runtime.aml`
   (the gitignored build directory, so installing never modifies tracked files)
   and installs the resulting AML from there.
3. Builds the pinned, TM2119-patched `power-profiles-daemon` and installs its
   systemd override.
4. Detects whether the installed Rembrandt RADV drivers are upstream-fixed. When
   any installed driver path is unfixed, it resolves a fixed distribution package
   for every installed architecture (64-bit and i686), downloads and extracts each
   candidate into a temporary sandbox, loads the extracted 64-bit driver through a
   temporary `VK_DRIVER_FILES` ICD to confirm the fixed `min_good_cu_per_sa`
   behavior, verifies the matching 32-bit candidate build/version, and only then
   transactionally installs or swaps the provider packages. On Nobara/Fedora a
   conflicting `mesa-vulkan-drivers-git-freeworld` provider is swapped for the fixed
   `mesa-vulkan-drivers-git` package without a full-system upgrade. If no fixed
   distribution candidate is available for any installed architecture, installation
   fails with guidance and leaves the current driver and legacy recovery state
   unchanged; no Mesa source build is attempted.
5. Installs `tm2119-cu-fix` from the repository script, verifies every installed
   RADV driver path after provisioning, and records each verified fixed driver
   SHA-256 in `/var/lib/tm2119-power/fixed-radv.manifest`. Once every path is
   verified upstream-fixed, legacy custom payloads, pre-fix backups, legacy
   manifests, and old Vulkan override files are retired without overwriting fixed
   drivers.
6. Installs the bundled `acpi_call` source at `/usr/src/tm2119_acpi_call-1.2.2/`
   and registers it with DKMS as `tm2119_acpi_call/1.2.2` so kernel-update hooks
   rebuild it automatically. If an existing managed DKMS or akmods `acpi_call`
   provider is present, it is reused without duplicate registration; non-provider
   legacy `/lib/modules/*/extra/acpi_call.ko` files and the old
   `/usr/local/lib/tm2119-power/acpi_call.ko` fallback copy are migrated/removed so
   automatic provisioning is the single path.
7. Installs `/usr/local/bin/tm2119-acpi-provision` and enables the root policy
   service, `/usr/local/bin/tm2119-power-profile`, its Python modules including the
   shared `/usr/local/lib/tm2119-power/optimizulina.py` detector copy, the shared
   `/usr/local/lib/tm2119-power/common.sh` helpers, and service pre-start hooks that
   recover `acpi_call` and run RADV verification. The service's RADV hook is
   non-fatal: failures are written to the journal without blocking the daemon, while
   `tm2119-cu-fix check`/`fix` and the installer's direct verification still exit
   non-zero.
8. Installs the system D-Bus policy (`/etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf`),
   polkit action (`org.tm2119.power-policy.modify`), and a polkit rule scoped to the
   installer's desktop user (`/etc/polkit-1/rules.d/50-tm2119-power-policy.rules`),
   then reloads/restarts the system bus before starting the service so it can own
   `org.tm2119.PowerPolicy`.
9. Ensures the patched PPD service is running, then runs the conflict-migration
   helper: records prior states once, stops/disables/masks `falcond.service`,
   migrates supported `auto-power-profile@dmy3k.github.io` settings into a new
   policy config without overwriting an existing one, disables the old extension
   while keeping it installed, disables GSD low-battery automation, and keeps the
   supported PPD `amdgpu_dpm` action at its recorded state unless
   `amdgpu_dpm_enabled` is enabled (default off).
10. Installs/updates the `xiaomi-power-osd@mhe10` extension (OSD/sensor, top-bar
    indicator and compact popup, `prefs.js` settings UI plus Appearance placement
    controls, and extension-local GSettings schema). The extension is staged in a
    temporary sibling directory and its schema is compiled with
    `glib-compile-schemas` before replacing the previous extension; copy/compile/swap
    failure preserves the previous extension and is reported without blocking the
    policy service restart. The installer probes `GetFocusedWindowState` and
    `GetUiVersion` after enabling and warns that a logout/login is needed when the
    running Shell still has cached old extension code or cannot enable it yet.
11. Starts `tm2119-power-profile.service` after migration and verifies that it owns
    `org.tm2119.PowerPolicy`.

With Secure Boot enabled, DKMS signs `acpi_call` with its generated MOK key; if
that key is not yet enrolled, installation warns instead of aborting and prints
the enrollment command (`sudo mokutil --import /var/lib/dkms/mok.pub`). Complete
the MOK enrollment during the next reboot; the service retries module loading
automatically after enrollment.

After installation, restart games and other running Vulkan applications. No
custom Vulkan ICD, `VK_ICD_FILENAMES`, login-cycle, or desktop environment change
is required.

## Kernel and Mesa updates

After a kernel update, `acpi_call` is rebuilt automatically by the distribution's
DKMS kernel hooks; no manual ACPI build or `./install.sh` rerun is required. The
service's pre-start helper `/usr/local/bin/tm2119-acpi-provision` also self-heals
a missing module by trying `modprobe acpi_call`, then a scoped
`dkms build -m tm2119_acpi_call -v 1.2.2 -k $(uname -r)` plus `insmod`, then a
direct compile from `/usr/src/tm2119_acpi_call-1.2.2/` against
`/lib/modules/$(uname -r)/build` into
`/run/tm2119-power/acpi-call/$(uname -r)`. It never invokes a package manager,
runs `dkms install`/unscoped autoinstall, or regenerates initramfs; if matching
headers are missing it exits non-zero with an actionable journal message.

After a distribution Mesa update, `tm2119-power-profile.service` starts normally even
if RADV verification fails, and its non-fatal `tm2119-cu-fix fix` pre-start hook
records any failure in the journal. When the updated 64-bit driver passes the live
`min_good_cu_per_sa` probe and the updated 32-bit driver is an unmodified
package-owned file from the same package build/source as the 64-bit driver,
`tm2119-cu-fix fix` verifies both paths, atomically refreshes
`/var/lib/tm2119-power/fixed-radv.manifest`, and exits zero without rerunning
`./install.sh` or modifying the drivers. If package identity/version alignment or
file integrity cannot be proven, or either driver is still unfixed, re-run
`./install.sh`: a repository-provided fixed RADV package is sandbox-verified and
installed for every installed architecture, and the installer fails with guidance
if no fixed candidate exists instead of building Mesa from source. The provisioning
helper is `scripts/provision-fixed-radv.sh`; `tm2119-cu-fix check` reports per-path
health (including package-sibling evidence only when verified), `tm2119-cu-fix fix`
leaves verified fixed drivers untouched, refreshes their manifest hashes, and fails
loudly if an installed path is unfixed/unverified, its legacy payload is missing, or
the manifest cannot be written, `tm2119-cu-fix restore` leaves fixed drivers
untouched while allowing hash-verified legacy rollback, and
`tm2119-cu-fix retire-legacy` retires legacy artifacts only after every installed
path is verified fixed. The test-only overrides
`TM2119_RADV_DRIVER_PATHS`, `TM2119_RADV_DRIVER`, `TM2119_RADV_FIXED_MANIFEST`,
`TM2119_VULKANINFO`, and `TM2119_PACKAGE_MANAGER` are listed in
[`../maintenance/testing.md`](../maintenance/testing.md); they are not needed for
normal installs.

## ACPI module recovery

`tm2119-power-profile.service` runs `/usr/local/bin/tm2119-acpi-provision` as an
`ExecStartPre` step before the RADV fix and the policy daemon. A healthy
`/proc/acpi/call` or a successful `modprobe acpi_call` returns immediately without
building. Otherwise the helper builds only `tm2119_acpi_call/1.2.2` for the running
kernel or compiles the installed source directly with the running kernel's headers.
Manual recovery uses the same helper:

```sh
sudo /usr/local/bin/tm2119-acpi-provision
journalctl -u tm2119-power-profile.service -b
```

If headers are missing, the journal names `/lib/modules/$(uname -r)/build`;
reinstall the distribution's kernel headers/meta-package. If Secure Boot rejects
the module signature, the journal reports a signature/MOK failure and prints
`sudo mokutil --import /var/lib/dkms/mok.pub`; enroll the key and reboot. The helper
never runs a package manager from boot.

## Conflict migration and update resilience

- **falcond:** if `falcond.service` exists, its prior enabled/active state is
  recorded once in `/var/lib/tm2119-power/conflict-state.json`, then the unit is
  stopped, disabled, and masked (`/etc/systemd/system/falcond.service -> /dev/null`)
  without deleting package files. The TM2119 service provides game profile
  switching and idle/screensaver inhibition. Missing falcond is not an error.
- **auto-power-profile:** when `auto-power-profile@dmy3k.github.io` is present,
  supported settings (`ac`, `bat`, `remember-user-profile`, `performance-apps`) are
  migrated into a new TM2119 policy config only if none exists; an existing policy
  config is never overwritten. Non-default `performance-apps-ac`/`performance-apps-bat`
  values are reported as ignored (fixed AC performance / unchanged battery behavior).
  The removed `weak-adapter-protection` setting, if enabled, is reported as not
  migrated and never activated. The old extension is disabled on install/reinstall
  while remaining installed; its original enabled state is recorded once.
- **GSD low-battery:** the desktop user's `power-saver-profile-on-low-battery` value
  is recorded once, set false while installed, and restored on uninstall.
- **PPD `amdgpu_dpm`:** original support/enabled state is recorded once; after the
  patched PPD is running, the action is enabled only when supported and when
  automatic policy and `amdgpu_dpm_enabled` are on (default off).
  `amdgpu_panel_power` is never enabled without `panel_power_savings`.
- **Update/upgrade resilience:** re-running `install.sh` preserves
  `/etc/tm2119-power/policy.conf` and the recorded conflict/action originals. Masks
  live in `/etc/systemd/system`, xray drop-ins in
  `/etc/systemd/system/xray-failover.timer.d`, runtime state in
  `/var/lib/tm2119-power`, and the DKMS source at
  `/usr/src/tm2119_acpi_call-1.2.2`. Service start and PPD restarts reconcile
  `amdgpu_dpm` and refresh/brightness/USB/xray state; a base `xray-failover.timer`
  update still receives the battery drop-in. Reinstall re-applies the falcond mask
  and disables conflicting automation without overwriting originals, keeps or reuses
  the managed `acpi_call` provider, and tolerates already-absent legacy modules.
  For RADV, a re-provisioned fixed driver is verified per installed architecture
  path and its hash recorded in `/var/lib/tm2119-power/fixed-radv.manifest`. A Mesa
  update that replaces both drivers with unmodified same-package files from a fixed
  build is accepted by package-sibling evidence after the 64-bit live probe passes,
  and service start refreshes the manifest automatically; a future driver hash that
  is neither recorded fixed, dynamically proven fixed, nor package-sibling verified
  is treated as unverified and fails loudly rather than being silently overwritten.
  RADV failures do not block the power-policy daemon at service start and remain
  visible in the journal and in `tm2119-cu-fix check`. Legacy
  payload/backup/manifest/override artifacts are retired only after every installed
  path is verified upstream-fixed; if any path remains unfixed or cleanup fails, the
  recovery state is preserved for retry.

## Uninstall

```sh
cd tm2119-power-control && ./uninstall.sh
```

`uninstall.sh` stops `tm2119-power-profile.service` (triggering SIGTERM cleanup),
then the migration helper restores recorded
falcond/auto-power-profile/GSD/`amdgpu_dpm` states and restores active
refresh/fullscreen-scaling/brightness/USB/xray side effects directly from
`/var/lib/tm2119-power/runtime-state.json` even when the service is already stopped.
It removes only the utility's DKMS registration (`tm2119_acpi_call/1.2.2`), its
source/build artifacts, `/usr/local/bin/tm2119-acpi-provision`, every recorded
legacy `acpi_call.ko` path, and the fallback copy, leaving any reused provider's
module files intact. It removes the policy config, runtime/conflict state,
desktop-user file, OSD prefs/extension, D-Bus/polkit files, and xray drop-in only
after all recorded restorations succeed. Fixed distribution RADV drivers are left
installed and untouched, and no old pre-fix backup is restored over them; legacy
custom-patched paths are rolled back by hash only when not fixed, and legacy
payload/backup/manifest/override files are retired only after supported cleanup
succeeds. If any conflict, side-effect, GSD, PPD action, RADV restoration, or
DKMS/legacy module cleanup fails, it reports the failure, exits non-zero, and
preserves the saved state, recorded module paths, bundled source, helpers, and
RADV recovery state for retry, while configfs `aml`/table cleanup still runs when
safe.

The uninstaller prefers the recorded desktop user in
`/etc/tm2119-power/desktop-user` when `SUDO_USER` or `logname` is unavailable or
identifies a different account, and uses that user's UID/session for `gdctl`,
conflict restoration, and extension cleanup.

It removes the custom PPD binary and systemd override, then restarts the
distribution's stock `power-profiles-daemon`. Distribution RADV packages are never
uninstalled. For the full path list, state files, and failure handling, see
[`../architecture/install-and-state.md`](../architecture/install-and-state.md) and
[`../maintenance/rollout-and-rollback.md`](../maintenance/rollout-and-rollback.md).
