# Tasks

## 1. Package-sibling verification

- [x] 1.1 Add shared package ownership/build-identity and installed-payload integrity helpers (rpm/dnf, dpkg/apt, pacman) reusable by `scripts/tm2119-cu-fix.sh` and `scripts/provision-fixed-radv.sh`; require same package build/source for the 64-bit and i686 driver paths and reject modified or unverifiable files.
- [x] 1.2 Extend `tm2119-cu-fix` per-path classification for `check`, `fix`, and `restore` to accept package-sibling evidence only when the active 64-bit driver passes the live fixed-behavior probe and the i686 file passes package identity/integrity checks; preserve legacy patched detection, missing-payload diagnostics, and mixed-architecture failures.
- [x] 1.3 Add `tests/test_cu_fix.py` cases with stubbed package-manager commands for same-package 32-bit success after a Mesa-style update, version/source mismatch rejection, modified-file rejection, missing package-metadata rejection, and restore leaving updated fixed drivers untouched.

## 2. Manifest self-healing

- [x] 2.1 Update `fix` to atomically record or refresh verified fixed-driver hashes for dynamically proven 64-bit paths and package-sibling-verified 32-bit paths in `/var/lib/tm2119-power/fixed-radv.manifest`; keep `check` and `restore` read-only and report manifest-write failures as non-zero.
- [x] 2.2 Add tests replaying the `27.0.0-5` → `27.0.0-6` incident: stale manifest hashes plus fixed same-package drivers with no legacy payload cause `check` to be healthy, `fix` to refresh the manifest and exit zero, and a second run to remain a no-op; cover manifest-write failure.

## 3. Non-blocking RADV service startup

- [x] 3.1 Change `systemd/tm2119-power-profile.service` so the RADV pre-start hook runs with failure ignored (`ExecStartPre=-/usr/local/bin/tm2119-cu-fix fix`) while keeping `install.sh`'s direct verification fatal; update service/install/UI tests that assert strict `ExecStartPre` ordering and behavior.
- [x] 3.2 Add or update tests proving `tm2119-cu-fix fix`/`check` still exit non-zero on unhealthy drivers while the installed service unit does not let that failure block daemon start, with the journal reason still produced by the hook.

## 4. Documentation and live-state record

- [x] 4.1 Update `docs/architecture/radv-cu-fix.md`, `docs/architecture/install-and-state.md`, `docs/user/installation.md`, and `docs/user/troubleshooting.md` for package-sibling verification, manifest refresh, and non-blocking service startup; update doc tests where asserted content changed.
- [x] 4.2 Record the 2026-12-28 Mesa 27.0.0-6 update/recovery and current fixed-driver state in `docs/operations/laptop-state.md` if that live record tracks the deployed RADV/manifest state.

## 5. Verification

- [x] 5.1 Run targeted `tests/test_cu_fix.py`, `tests/test_provision_radv.py`, `tests/test_install.py`, `tests/test_ui_install.py`, and `tests/test_docs.py`, then the full suite with `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests`; all must pass after the final edit.
- [x] 5.2 Run `openspec validate radv-update-resilience --strict` and `openspec validate --all --json`; confirm the change is valid and no unrelated active changes are affected.
