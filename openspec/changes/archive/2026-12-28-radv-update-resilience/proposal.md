# Proposal

## Why

A system Mesa update (`mesa-vulkan-drivers-git 27.0.0-5` → `27.0.0-6`) replaced both installed RADV driver files while `fixed-radv.manifest` still held hashes from the previous build. `tm2119-cu-fix` verified the new 64-bit driver dynamically, but the 32-bit driver depends on an exact recorded hash, so it was treated as unverified and left with a missing legacy payload. `fix` exited non-zero, `ExecStartPre` failed, and `tm2119-power-profile` entered a restart loop, leaving the power-policy daemon and `org.tm2119.PowerPolicy` unavailable after a routine update.

## What Changes

- Treat an installed 32-bit RADV driver as verified upstream-fixed when the active 64-bit driver passes the live `min_good_cu_per_sa` probe and the 32-bit driver is an unmodified package file from the same package build/source as the 64-bit driver; fail closed when package identity, version alignment, or file integrity cannot be proven.
- Refresh `fixed-radv.manifest` atomically from `tm2119-cu-fix fix` when drivers are verified (including package-sibling proof and dynamically verified 64-bit drivers), so later Mesa updates self-heal without rerunning `install.sh` or downgrading hashes.
- Keep `tm2119-cu-fix check` and `fix` exit codes and diagnostics for unhealthy or unverifiable drivers, while making the service's pre-start RADV hook non-fatal: `tm2119-power-profile` starts even when RADV verification fails, and the failure reason remains visible in the service journal.
- Update the RADV and installation specs, architecture/user docs, service unit tests, and helper tests for sibling verification, manifest refresh, and non-blocking service startup.

## Capabilities

### Modified Capabilities

- `radv-cu-fix`: per-path verification accepts same-package 32-bit sibling evidence when the 64-bit driver is dynamically proven fixed; `fix` refreshes recorded hashes; service startup logs RADV failures without blocking the power daemon.
- `power-policy-installation`: upgrading system RADV packages no longer requires rerunning the installer to keep the power-policy service startable, and RADV verification failures do not prevent the installed power-policy service from running.

## Impact

Affected files: `scripts/tm2119-cu-fix.sh`, `scripts/common.sh` (shared package-identity helpers if needed), `systemd/tm2119-power-profile.service`, `tests/test_cu_fix.py`, service/install tests, `docs/architecture/radv-cu-fix.md`, `docs/architecture/install-and-state.md`, `docs/user/installation.md`, `docs/user/troubleshooting.md`, and OpenSpec `radv-cu-fix` / `power-policy-installation` specs.

Immediate live recovery already refreshed `/var/lib/tm2119-power/fixed-radv.manifest` with the current package-verified hashes and restarted `tm2119-power-profile`; this change prevents recurrence.
