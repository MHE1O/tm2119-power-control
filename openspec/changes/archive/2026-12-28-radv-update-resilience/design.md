# Design

## Context

See `proposal.md` for motivation. Current constraints:

- `scripts/tm2119-cu-fix.sh` classifies an installed path as upstream-fixed only by a matching recorded SHA-256 in `/var/lib/tm2119-power/fixed-radv.manifest` or, for the 64-bit path, by the active `RADV_DEBUG=info` probe (`min_good_cu_per_sa` equals the highest populated-SA CU count).
- Only a 64-bit `vulkaninfo` exists on the target toolchain; the i686 RADV driver cannot be dynamically loaded by that probe.
- `scripts/provision-fixed-radv.sh` already knows how to identify package owners for installed driver paths across `rpm`/`dnf`, `dpkg`/`apt`, and `pacman`, and records verified hashes after sandbox verification.
- `systemd/tm2119-power-profile.service` currently has `ExecStartPre=/usr/local/bin/tm2119-cu-fix fix`, so any helper failure prevents the policy daemon and D-Bus service from starting.
- Existing tests explicitly assert the strict `ExecStartPre` and mixed-architecture failures; those assertions must change with the behavior.

## Goals / Non-Goals

**Goals:**
- Self-heal fixed-driver verification after a distribution Mesa/RADV update when both architecture files come from the same fixed package build and the 64-bit driver is dynamically proven fixed.
- Preserve fail-closed behavior when identity, version alignment, integrity, or dynamic proof is missing.
- Keep `tm2119-cu-fix check`/`fix` actionable and non-zero on unhealthy drivers while isolating the power-policy daemon from RADV failures at service start.

**Non-Goals:**
- Replacing `provision-fixed-radv.sh` package provisioning, swapping provider packages, or abandoning sandbox verification during install.
- Adding a 32-bit Vulkan loader or dynamic 32-bit runtime probe.
- Automatically downgrading or modifying distribution driver files inside `ExecStartPre`.
- Changing `install.sh`'s own fatal verification behavior when the installer runs explicitly.

## Decisions

### 1. Package-sibling verification for updated 32-bit RADV drivers

`tm2119-cu-fix` will accept a 32-bit driver as upstream-fixed without a recorded manifest hash only when all of the following hold:

1. The affected Rembrandt topology is present and the active 64-bit RADV path passes the existing live fixed-behavior probe.
2. Both installed driver paths are owned by installed distribution packages reported by the host package manager (`rpm`/`dnf`, `dpkg`/`apt`, or `pacman`).
3. Their package build identity proves they belong to the same build/source: RPM name + EVR + `SOURCERPM`; Debian source package + source version and matching binary version; pacman matching upstream version/build identity for the paired RADV packages. If the manager cannot provide a reliable identity, reject rather than guess.
4. Each installed driver file matches the package's recorded payload hash/metadata (RPM package digest verification, `dpkg --verify`, or `pacman -Qkk`); modified files are rejected.
5. The 32-bit path is not being handled as a legacy patched build by the existing payload/backup logic.

Reuse the package-manager detection/ownership approach already implemented in `scripts/provision-fixed-radv.sh`; extract shared helpers into `scripts/common.sh` only if both scripts need the same logic, avoiding a second convention. The helper must work without network access and without modifying drivers.

Classification flow per path in `check`, `fix`, and `restore`:

- Recorded hash matches current file -> verified fixed.
- 64-bit path and live probe fixed -> verified fixed.
- 32-bit path plus sibling proof above -> verified fixed.
- Legacy patched payload match -> legacy patched.
- Otherwise -> unverified/unfixed; preserve current failure messages, including missing-payload wording and unverifiable-state errors.

`check` and `restore` remain read-only. `fix` records the current hashes for verified paths (including both dynamically proven 64-bit and sibling-verified 32-bit paths) using the existing atomic temp-file + `mv` manifest logic. If verification succeeds but the manifest cannot be written, `fix` reports an error and exits non-zero. Stale entries for other paths are preserved; entries for all currently installed verified paths are refreshed. `restore` leaves sibling-verified paths untouched so an old pre-fix backup is never copied over an updated fixed driver.

Rejected alternative: trusting any newer Mesa package version because upstream includes the fix. Git snapshots/backports do not encode the fix in the version, and unrelated hash drift should still fail closed.

### 2. Non-blocking RADV verification at service start

Change `systemd/tm2119-power-profile.service` to:

```ini
ExecStartPre=-/usr/local/bin/tm2119-cu-fix fix
```

The `-` prefix keeps the helper running and journaling its output/diagnostics on every start, but systemd ignores a non-zero exit and starts `python3 -m tm2119_power daemon`. `tm2119-cu-fix fix` and `check` keep their strict command-level exit codes, and `install.sh` keeps its direct fatal `tm2119-cu-fix fix` invocation after provisioning. The daemon owns no dependency on RADV state, so separating verification from daemon availability does not alter power-policy behavior.

Rejected alternative: removing the RADV `ExecStartPre` entirely. Keeping the non-fatal hook preserves startup-time verification, self-healing manifest refresh, and journal visibility without creating a second service or timer.

### 3. Documentation and tests

Update `docs/architecture/radv-cu-fix.md`, `docs/architecture/install-and-state.md`, `docs/user/installation.md`, `docs/user/troubleshooting.md`, and related doc tests to describe sibling verification, manifest refresh, and non-blocking service startup. Update service assertions in `tests/test_cu_fix.py`, `tests/test_install.py`, and `tests/test_ui_install.py`; add `tests/test_cu_fix.py` coverage using stubbed package-manager commands in a temporary PATH for same-package success, version/source mismatch, modified-file rejection, manifest refresh, manifest-write failure, and restore behavior.

## Risks / Trade-offs

- **Cross-architecture build mismatch**: distro could theoretically ship a 32-bit driver from a different source/patch set. Mitigated by requiring package build/source identity, file integrity, and a fixed 64-bit live probe from the same build; fail closed otherwise.
- **Package-manager command differences**: rpm/dpkg/pacman queries vary. Centralize identity/integrity helpers and test stubs for each manager; unsupported or inconclusive metadata remains a failure.
- **Non-blocking startup could hide an unfixed driver from casual users**: journal still records the failure, `tm2119-cu-fix check` remains non-zero, and docs/troubleshooting retain explicit commands. This is preferable to losing Fn+K/power policy after every Mesa update.
- **Manifest write failure**: `fix` reports non-zero; because service start is non-fatal, the daemon still starts, and verification remains provable on the next run.
- **RPM package digest query on large Mesa packages**: only the two driver paths need verification, not a full package scan; query cached package metadata rather than re-hashing the whole package if possible.

## Migration Plan

No persistent data format migration is needed; `/var/lib/tm2119-power/fixed-radv.manifest` keeps the same `path<TAB>sha256` format. On the first `fix` after this change, updated same-package drivers refresh their entries automatically. The existing live system already recovered by refreshing the manifest to the current 27.0.0-6 hashes; implementation tests must reproduce that incident with fixtures rather than depending on live package state.

## Open Questions

None blocking.
