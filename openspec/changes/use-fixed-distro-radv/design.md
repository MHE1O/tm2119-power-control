# Design

## Context

`install.sh` currently calls `scripts/build-install-radv-rembrandt.sh`, which downloads pinned Mesa 26.2.6, applies `patches/mesa-rembrandt-empty-sa-ps-cu-mask.patch`, builds `libvulkan_radeon.so` for x86_64 and i686, and copies the payload to `/usr/local/lib/tm2119-power/mesa/`. That script also installs `/usr/local/bin/tm2119-cu-fix`; if it is retired, the new flow must install the helper directly or `ExecStartPre=/usr/local/bin/tm2119-cu-fix fix` fails. `tm2119-cu-fix fix` saves a stock backup in `/var/lib/tm2119-power/backup/` and atomically overwrites the distribution drivers. The live install has old patches, a pre-fix stock backup from the Oct 29 `mesa-vulkan-drivers-git-freeworld 26.4.0-1.git.20261029.1c3a936` package, and no manifest yet because the installed helper predates the manifest logic.

Upstream Mesa commit `8d62ae46` (Mesa 26.3.2) fixes the empty-SA calculation. The active installed package is the older PikaOS `mesa-vulkan-drivers-git-freeworld` provider; Nobara's `nobara-updates` repository contains `mesa-vulkan-drivers-git 27.0.0-5.git.20261209.d3d6efe` (and base `mesa-vulkan-drivers 26.3.2-1`), and the `mesa-vulkan-drivers-git` package provides `mesa-vulkan-drivers-git-freeworld` and `mesa-vulkan-drivers`. A dry-run swap replaces both freeworld architecture packages without dependency conflicts. Extracting the available `mesa-vulkan-drivers-git 27.0.0-5` x86_64 RPM and loading its driver through a temporary `VK_DRIVER_FILES` ICD produced `max_good_cu_per_sa = 6`, `min_good_cu_per_sa = 6`, `cu_mask[SE0][SA0] = 0x3f`, `cu_mask[SE0][SA1] = 0x0` for device `0x1681`.

The current `tm2119-cu-fix` `affected_topology()` checks only hardware topology (`0x1681`, empty SA1, `max_sa_per_se == 2`), not whether the installed driver has the fix. Also, `vulkaninfo` is only available as an x86_64 binary on this toolchain, so a single loader probe cannot classify the i686 driver. The helper must classify each installed driver path independently, using recorded verified hashes from provisioning for the 32-bit path and active-loader evidence for 64-bit.

## Goals / Non-Goals

**Goals:**
- Remove Mesa source downloading, building, and patching from the default installation and maintenance path.
- Detect and verify upstream-fixed RADV behavior per installed driver path and use available fixed distribution packages for 64-bit and i686 drivers.
- On Nobara/Fedora, perform the required package swap/upgrade (for example `mesa-vulkan-drivers-git-freeworld` to `mesa-vulkan-drivers-git`) only after sandbox-verifying the candidate fixed driver set.
- Make `tm2119-cu-fix`/service checks accept verified upstream-fixed paths, preserve them, and safely retire legacy custom payload/backups, overrides, and manifest state only after every installed path is fixed.
- Leave fixed distribution drivers intact on uninstall.

**Non-Goals:**
- Building or shipping a fallback Mesa source payload.
- Changing PPD, ACPI, power-policy, or extension behavior.
- Overriding base Mesa libraries or deciding freeworld VA-API codec policy; only the RADV Vulkan provider needed for this fix is provisioned.
- Automatically upgrading unrelated distribution packages or suppressing package-manager errors.

## Decisions

### Per-driver-path fixed-state classification

A single 64-bit `vulkaninfo` run cannot prove the i686 driver is fixed. Provisioning therefore establishes and records trusted fixed hashes per installed driver path, and `tm2119-cu-fix` evaluates each path independently:

- Detection of the affected hardware topology remains based on active `RADV_DEBUG=info` output (`0x1681`, empty SA1, `max_sa_per_se = 2`).
- Dynamic upstream-fix evidence comes from `vulkaninfo` unsetting `VK_ICD_FILENAMES`/`VK_DRIVER_FILES`: parse populated `cu_mask[SE*][SA*]` counts and `min_good_cu_per_sa`, and treat the 64-bit driver as fixed when `min_good_cu_per_sa` equals the maximum populated-SA CU count (6 on TM2119 Rembrandt; old/unfixed is 2).
- Sandbox candidate verification of the 64-bit driver establishes fixed behavior; the matching i686/32-bit driver from the same sandbox-verified package build/version is verified as a fixed package artifact (and dynamically loaded when a 32-bit loader is available). The installer records each installed driver path's verified SHA-256 in persistent state (for example `/var/lib/tm2119-power/fixed-radv.manifest`) after verification of the installed files.
- `tm2119-cu-fix check|fix|restore` classifies every path separately as verified-upstream-fixed (hash matches recorded fixed hash or active 64-bit dynamic evidence), legacy-patched (hash matches legacy payload/manifest), or unfixed/unverified. A driver hash unknown after a future package upgrade is unverified rather than silently accepted or overwritten; the helper reports it and the installer/verification flow must re-verify and update the recorded hash.
- Mixed architecture states are explicit: 64-bit fixed + i686 legacy/unfixed is unhealthy; 64-bit legacy + i686 fixed handles each path independently in `fix`/`restore`/retirement.

### Provision fixed distribution packages instead of compiling Mesa

- Identify installed RADV provider packages for every existing driver path (64-bit and i686) with package ownership (`rpm -qf`, `dpkg -S`, `pacman -Qo`). Package names/paths vary: Fedora/Nobara `mesa-vulkan-drivers*`, Arch `vulkan-radeon`/`lib32-vulkan-radeon`, Debian/Ubuntu `mesa-vulkan-drivers` (multiarch variants).
- When any installed driver path is unfixed, find fixed repository candidates for every installed architecture. Prefer a replacement providing the installed provider's capability and newest fixed build; on Nobara this resolves conflicting PikaOS `mesa-vulkan-drivers-git-freeworld` to `nobara-updates` `mesa-vulkan-drivers-git` (which provides both names). For base `mesa-vulkan-drivers`, upgrade that package normally.
- Candidate verification before replacement: download candidate package artifacts to a temp directory, extract drivers, load the 64-bit candidate through a temporary `VK_DRIVER_FILES` ICD (`VK_ICD_FILENAMES`/`VK_DRIVER_FILES` controlled) and assert fixed `min_good_cu_per_sa`/populated-SA parity; require the matching i686/32-bit candidate package from the same fixed build/version and verify its file/build identity. Reject candidate sets where any installed architecture lacks a fixed candidate.
- Perform the package operation only after verification: `dnf swap`/`dnf install` (Fedora/Nobara), `apt-get install --only-upgrade`/install (Debian/Ubuntu), or `pacman -S` (Arch) for exact provider packages. Do not perform an implicit full-system upgrade; if dependencies require additional unrelated upgrades, fail with the exact command guidance instead of forcing them.
- After provisioning, verify installed driver paths (hash/recorded manifest and dynamic 64-bit probe where applicable). If candidate verification fails or no fixed build exists, exit non-zero with guidance and leave the current driver/legacy recovery state unchanged; never fall back to downloading or compiling Mesa.

Alternative considered: keep the source build as an automatic fallback. Rejected because the fix is already in available distro packages and a source fallback would reintroduce maintenance, ABI drift, and overwriting fixed drivers.

### Retire the custom build, patch, and old overrides from the default flow

- Remove the call to `scripts/build-install-radv-rembrandt.sh` from `install.sh`, remove Mesa build dependency installation from default install, and retire `scripts/build-install-radv-rembrandt.sh` and `patches/mesa-rembrandt-empty-sa-ps-cu-mask.patch` from the default flow once migration tests pass.
- Install `/usr/local/bin/tm2119-cu-fix` directly from `scripts/tm2119-cu-fix.sh` in the new install/provisioning path and test that the installed helper matches the repository script. Keep `tm2119-cu-fix` as detection/verification and legacy-cleanup CLI: `fix` succeeds no-op only when every installed path is verified fixed; unfixed/unverified affected paths fail loudly (service `ExecStartPre`); legacy payload matching remains only while migration is pending.
- Remove `/usr/local/lib/tm2119-power/mesa` payload installation and Mesa build toolchain requirements from normal installs.
- Legacy cleanup includes the old custom Vulkan override files created by earlier installers: `/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, and `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json`. These must be removed during migration even if the old build script is no longer invoked, otherwise applications can still be pointed at a deleted custom payload.

### Handle legacy installations and backups safely

- Existing deployments may have old custom payloads, old PikaOS package files, pre-fix stock backups, old Vulkan overrides, and either the old helper or the repo helper with manifest logic. The live host currently has no manifest, so migration must not require one.
- Flow: detect per-path state → provision verified fixed distribution drivers for every installed architecture → confirm every path is verified fixed → then remove legacy payload directory, pre-fix stock backup files, manifest/state, and the three legacy override files. Never copy an old pre-fix backup over a fixed path.
- If only some installed paths are fixed (for example partial package upgrade/failure), shared legacy payload/backup/manifest/override artifacts are retained for recovery and the remaining unhealthy path is reported; retirement is deferred.
- `restore`/uninstall: each upstream-fixed/verified path is left untouched. Legacy restore-to-backup behavior remains only for legacy patched paths when no fixed driver is active. Preserve recovery state and exit non-zero when package provisioning, verification, or artifact cleanup fails.
- The old helper and missing-manifest state are handled by installing the current helper during upgrade and basing retirement on verification of every installed path plus legacy artifact presence, not solely manifest lookup.

### Verification and failure behavior

- Candidate verification happens before package replacement; a candidate that prints `min_good_cu_per_sa = 2` or lacks populated-SA parity is rejected.
- After verified swap/install, both installed architecture paths have verified hashes recorded and `ExecStartPre=tm2119-cu-fix fix` must succeed on fixed drivers without any payload. If a future package downgrade leaves an unfixed/unverified driver, service startup fails loudly rather than silently patching with an old build.
- Package-manager commands run as root during explicit install/uninstall; rollback is to reinstall the previous provider package if needed, never to restore a pre-fix backup over a fixed driver.

## Risks / Trade-offs

- **No fixed package in the distro repository** → install deliberately fails with explicit package-update guidance; the user must enable/update a repo that provides fixed Mesa rather than expecting a source build.
- **Distro package naming and multiarch differences** → detect providers by ownership of installed driver paths and verify candidate packages for every installed architecture; test Fedora/Nobara, Arch, and Debian/Ubuntu command construction separately.
- **Accidentally swapping to a package that is newer but still unfixed** → sandbox-verify the candidate 64-bit driver and require matching 32-bit candidate build identity before the package transaction; abort on verification failure.
- **32-bit verification limitations** → `vulkaninfo` is 64-bit only on the target host; record verified fixed hashes for both architecture paths from the sandbox-verified candidate set and require i686 package/build identity; dynamically load 32-bit when a loader exists.
- **Mixed-architecture state after partial upgrade** → classify/check every path separately, defer shared legacy artifact retirement until every installed path is fixed, and test both mixed directions.
- **Stale legacy Vulkan overrides outliving payload removal** → explicitly remove `/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, and `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json` during migration and test that `read_topology`/desktop Vulkan loads use the distro driver.
- **Removing the build script drops helper installation** → install `tm2119-cu-fix` directly from the new install path and assert its content matches the repository script in tests.
- **Legacy migration without manifest** → do not depend on manifest presence; verify all fixed drivers before deleting old payload/backup/override files, and preserve old state on any failure.
- **Base Mesa 26.3.2 update side effects** → base Mesa updates may replace `mesa-libgallium-freeworld` with stock `mesa-libgallium`; this change only provisions RADV and records that unrelated VA-API side effect in docs/tests as needed.

## Migration Plan

1. Implement per-path fixed-state detection/recorded hashes, candidate package selection and sandbox verification, package swap/install, helper installation, legacy retirement, and updated `tm2119-cu-fix` behavior.
2. On the current Nobara host, the flow detects the old PikaOS `mesa-vulkan-drivers-git-freeworld 26.4.0` provider, downloads/verifies `nobara-updates` `mesa-vulkan-drivers-git 27.0.0-5` (64-bit + i686), swaps the provider packages, verifies fixed `min_good_cu_per_sa = 6` and records fixed hashes for both paths, removes the old payload/backup/manifest plus legacy overrides, and installs the updated `tm2119-cu-fix`.
3. Run the pending base Mesa updates separately; confirm fixed Vulkan driver remains and `tm2119-cu-fix check` stays healthy.
4. Uninstall leaves fixed distribution RADV packages installed and removes only utility payload/state and legacy overrides after supported cleanup.
5. Rollback: reinstall the previous provider package manually if required; do not restore pre-fix backups over fixed drivers.

## Open Questions

None blocking. Distro-specific package-manager edge cases can be refined during implementation without changing the fixed-driver-provisioning approach.
