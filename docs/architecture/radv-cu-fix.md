# Rembrandt RADV correction

This page describes the TM2119 Rembrandt RADV issue, the fixed-distribution driver
provisioning flow, per-path hash verification, and legacy artifact retirement.
Operator steps are in [`../user/installation.md`](../user/installation.md) and
recovery commands are in [`../user/troubleshooting.md`](../user/troubleshooting.md).

## The issue and the upstream fix

On the affected TM2119, Rembrandt reports six active CUs in SE0/SA0 and an empty SA1.
Mesa's generic GFX10.3 pixel-shader heuristic interpreted that topology as asymmetric
and returned a two-CU mask, restricting pixel shaders to one of three WGPs. The
historical patch returned the full CU mask when an SE/SA slot is empty; it preserved
the original heuristic when all populated arrays are genuinely asymmetric.

Validation through the unmodified Valheim capture harness showed repeatable
default-present improvement from **22.297 FPS / 7.176 W GFX** to **44.948 and 44.962
FPS / 14.599 and 15.343 W GFX**. SQTT wave-cycle attribution changed from **97.46% /
1.27% / 1.26%** across WGP0/1/2 to **33.32% / 33.34% / 33.34%**. Immediate presentation
measured **50.722 FPS** by elapsed time. These are sustained main-menu results, not a
claim of identical playable-world Windows parity or a raw harness GREEN verdict.

Upstream Mesa commit `8d62ae46` fixed the empty-SA calculation (included in Mesa
26.3.2 and later); the correction changes no firmware, ACPI, SMU, kernel, clock-gating,
or power-limit state. The installer now provisions fixed distribution RADV drivers
instead of applying the historical custom build.

## Fixed-distribution provisioning

On Nobara/Fedora the installer resolves a conflicting provider such as
`mesa-vulkan-drivers-git-freeworld` to a fixed package such as
`mesa-vulkan-drivers-git`; on Arch, Debian, and Ubuntu it upgrades/provisions the
owning fixed driver package for every installed architecture. Candidate packages are
downloaded and extracted to a temporary sandbox first: the extracted 64-bit driver
is loaded via a temporary `VK_DRIVER_FILES` ICD and must report
`min_good_cu_per_sa` equal to the populated SA CU count (6 on TM2119 Rembrandt;
old/unfixed is 2), and the matching i686/32-bit candidate must have the same
build/version identity and contain the 32-bit driver. Missing or unfixed candidates
are rejected with guidance and the current driver/legacy recovery state is left
unchanged; no Mesa source build is attempted.

The provisioning helper is `scripts/provision-fixed-radv.sh`, invoked by
`install.sh` before the service helpers are installed. It supports Arch (`pacman`),
Fedora/Nobara (`dnf`), and Debian/Ubuntu (`apt-get`). It never performs an implicit
full-system upgrade and never downloads or compiles Mesa from source; the historical
custom source-build flow is gone.

`install.sh` then installs `tm2119-cu-fix` from the repository script
(`scripts/tm2119-cu-fix.sh` to `/usr/local/bin/tm2119-cu-fix`), runs
`tm2119-cu-fix fix` to verify every installed driver path, and records each verified
fixed driver SHA-256 in `/var/lib/tm2119-power/fixed-radv.manifest`.

## Per-path classification and hashes

Each installed driver path is classified independently:

- The candidate scan covers the distribution's 64-bit and 32-bit RADV driver paths
  (`/usr/lib64/`, `/usr/lib/x86_64-linux-gnu/`, `/usr/lib/`, `/usr/lib32/`,
  `/usr/lib/i386-linux-gnu/` `libvulkan_radeon.so`). Installed paths that exist are
  examined; absent paths are skipped.
- Verified upstream-fixed hashes (SHA-256) are recorded per path in
  `/var/lib/tm2119-power/fixed-radv.manifest`; the 64-bit path can also be proven fixed
  by live `vulkaninfo` evidence, while the 32-bit path relies on its recorded verified
  hash because `vulkaninfo` is only available as a 64-bit binary on this toolchain.
- Legacy custom-patched drivers are recognized by hash only while migration is
  pending. The legacy manifest `tm2119-cu-fix.manifest` is stored next to the stock
  backup directory (`/var/lib/tm2119-power/backup/`), with backups
  `libvulkan_radeon.so.stock` (64-bit) and `libvulkan_radeon.so.stock.i686` (32-bit);
  the custom payloads lived under `/usr/local/lib/tm2119-power/mesa/`.
- A future driver hash that is neither recorded fixed nor dynamically proven fixed is
  treated as unverified rather than silently accepted or overwritten.

## Helper commands and service wiring

`systemd/tm2119-power-profile.service` runs `ExecStartPre=/usr/local/bin/tm2119-cu-fix
fix` before the daemon. A non-zero exit prevents silent service startup on an
affected system and the journal shows the unhealthy path. All installed driver paths
verified upstream-fixed allow startup without a custom payload.

The supported commands are `tm2119-cu-fix check`, `tm2119-cu-fix fix`,
`tm2119-cu-fix restore`, and `tm2119-cu-fix retire-legacy`.

- `tm2119-cu-fix check` reports fixed paths healthy without requiring a custom
  payload, reports legacy patched builds healthy while their payload matches, and
  fails when the affected topology has any unfixed/unverified path or missing required
  payload. A configured nonexistent driver path is reported as not found and exits
  non-zero.
- `tm2119-cu-fix fix` leaves verified fixed paths untouched, still installs a legacy
  payload only for a path whose migration is incomplete, and exits non-zero if any
  installed path remains unfixed/unverified or skipped. It backs up stock before
  replacing a legacy path, preserves the original stock backup when upgrading a
  recorded patched build, and refuses unknown driver states without overwriting the
  backup.
- `tm2119-cu-fix restore` leaves verified fixed drivers untouched even when an old
  pre-fix backup exists, and applies hash-verified legacy rollback semantics per
  remaining legacy path (equal to backup = stock in place; matching current or
  recorded patched payload with differing backup = rollback verified by hash; missing
  payload or unknown hash = explicit failure, never a claim of stock). Old installs
  without a legacy manifest are handled by classifying each path from its recorded
  fixed hash or legacy payload/backup hash.
- `tm2119-cu-fix retire-legacy` retires legacy artifacts only after every installed
  path is verified upstream-fixed.

## Legacy artifact retirement

Legacy custom payloads under `/usr/local/lib/tm2119-power/mesa`, pre-fix stock
backups under `/var/lib/tm2119-power/backup` (including their
`tm2119-cu-fix.manifest`), legacy manifest state, and old Vulkan override files
(`/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`,
`/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json`) are retired only after
every installed driver path is verified upstream-fixed. Partial fixed/legacy states
defer shared retirement and preserve recovery state; cleanup failures are reported
and keep the state needed for retry. Uninstall leaves fixed distribution RADV
packages installed and untouched and never restores a pre-fix backup over them.

The exact per-path and retirement contract is in
[`../../openspec/specs/radv-cu-fix/spec.md`](../../openspec/specs/radv-cu-fix/spec.md)
and the installer contract is in
[`../../openspec/specs/power-policy-installation/spec.md`](../../openspec/specs/power-policy-installation/spec.md).

## Test hooks

The RADV helper and provisioning tests use test-only environment overrides to point
driver scans, manifests, probes, and package operations at sandbox fixtures:
`TM2119_RADV_DRIVER_PATHS`, `TM2119_RADV_DRIVER`, `TM2119_RADV_FIXED_MANIFEST`,
`TM2119_VULKANINFO`, and `TM2119_PACKAGE_MANAGER` (plus related fixture overrides
listed in [`../maintenance/testing.md`](../maintenance/testing.md)). They are not
needed for normal installs.
