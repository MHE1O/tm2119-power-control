# Proposal

## Why

The utility currently builds a pinned Mesa 26.2.6 RADV driver from source and patches it for Rembrandt's empty second shader array, then overwrites distribution drivers with that payload. Upstream Mesa fixed this bug in commit `8d62ae46` (included in Mesa 26.3.2 and later), and the available Nobara `mesa-vulkan-drivers-git 27.0.0-5` RPM has been verified in a temporary sandbox to expose `min_good_cu_per_sa = 6` for Rembrandt. Relying on a pinned source build is now unnecessary manual maintenance and risks overwriting a newer fixed driver or restoring a pre-fix backup; the utility should use the fixed distribution driver instead. The current topology-only check in `tm2119-cu-fix` also cannot distinguish an upstream-fixed driver from a buggy stock driver, so the detection and migration contract must change with the installer.

## What Changes

- Replace the default Mesa source download/build/patch step with fixed-driver detection and distribution package provisioning:
  - verify whether the active Rembrandt RADV driver contains the upstream fix (`min_good_cu_per_sa`/populated-SA calculation, e.g. 6 CUs on TM2119);
  - use/install available fixed distribution packages for both 64-bit and i686 RADV, including swapping conflicting provider packages such as Nobara's old `mesa-vulkan-drivers-git-freeworld` for `mesa-vulkan-drivers-git`;
  - fail with actionable guidance and no source-build fallback when no fixed distribution package is available.
- Update `tm2119-cu-fix` so upstream-fixed drivers are classified per installed driver path (64-bit and i686), recorded from sandbox-verified builds, healthy, and never overwritten; `fix` is a no-op only for verified fixed paths, and unfixed/unverified affected paths fail loudly.
- Make legacy custom-payload retirement safe: retire old custom RADV payloads, pre-fix backups, manifest/state, and legacy Vulkan override files only after every installed driver path is verified upstream-fixed; preserve recovery state if migration or cleanup fails and never restore a pre-fix backup over fixed drivers.
- Leave fixed distribution RADV drivers installed on uninstall; do not replace them with the old pre-fix backup.
- Remove the default Mesa source build/patch flow and its build dependencies from installation, while ensuring the updated `tm2119-cu-fix` helper is installed directly by the new flow and retaining compatibility/migration behavior for existing installs.

## Capabilities

### Modified Capabilities

- `radv-cu-fix`: fixed upstream RADV drivers are accepted as healthy without custom payloads; fix/restore detect and preserve them instead of overwriting or rolling back to pre-fix backups; legacy artifacts are retired safely.
- `power-policy-installation`: installer provisions fixed distribution RADV packages (including package swaps/upgrades) instead of compiling Mesa, verifies 64-bit/i686 driver behavior, and preserves fixed drivers on uninstall.

## Impact

Affected: `scripts/build-install-radv-rembrandt.sh` and `patches/mesa-rembrandt-empty-sa-ps-cu-mask.patch` (retire/remove from default flow), `scripts/common.sh`, new fixed-RADV provisioning logic/helper, `scripts/tm2119-cu-fix.sh`, `install.sh`, `uninstall.sh`, `power/tm2119_power/system.py` only if driver paths change, RADV/install tests, and `README.md`.

Dependencies: distribution Mesa/Vulkan packages and existing package managers (`dnf`/`rpm`, `pacman`, `apt`/`dpkg`). No policy, PPD, ACPI, or D-Bus behavior changes.
