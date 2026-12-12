# Proposal

## Why

The core power-profile service is healthy (20/20 tests pass, AML in sync with its DSL, live RADV check passes), but an audit found confirmed bugs in the multi-driver `tm2119-cu-fix` refactor, install/build hygiene, and Fn+K hotkey timing, plus dead elements and unrelated junk accumulated at the repo root. This change fixes the confirmed bugs and archives the dead elements without changing profile semantics or values. Proposed default scope is the conservative option ("Scope A" from exploration, plus the Fn+K fix below); deeper refactors are listed as out of scope pending a separate decision.

## What Changes

- Fix `tm2119-cu-fix fix`: if any affected driver is skipped (e.g. missing patched payload), exit non-zero instead of silently succeeding, so the service `ExecStartPre` does not report success while a driver remains unpatched.
- Fix `tm2119-cu-fix restore`: distinguish "payload missing, cannot verify" from "stock driver already in place"; never claim no rollback is needed when the installed driver may still be the patched one. Uninstall must not silently leave the patched RADV behind.
- Fix `tm2119-cu-fix check`: report a nonexistent configured driver as not found rather than "not patched; missing payload".
- Fix the Fn+K stale-read race: after a WMI hotkey event the daemon sleeps a fixed 0.55s (only ~50ms margin over the firmware's ~500ms `_Q24` wait) and then unconditionally applies/shows whatever STNM it reads — if the firmware has not updated STNM yet, it re-applies and re-announces the *current* profile (observed: pressing Fn+K on Eco shows Eco again and the press is swallowed; a second press works). Replace the fixed sleep + single read with polling STNM until it differs from the current value (bounded timeout); if it never changes, do not re-apply or show an OSD.
- Stop writing the compiled AML into the repo tree during install: build it under `.build/` (or a temp dir) instead of `acpi/tm2119-runtime.aml`. Remove the checked-in AML duplicate or keep it only if a documented fallback needs it (currently install always recompiles; verified byte-identical today).
- Stop keeping a stale 32-bit RADV payload when a new i686 build is skipped/fails and the 64-bit payload is updated; re-fetch a corrupt/partial Mesa archive instead of failing on its checksum forever.
- Stop installing `__pycache__` bytecode (`cp -a` of `power/tm2119_power`) into `/usr/local/lib`.
- Archive/remove unrelated root junk: the OpenCode session transcript (`session-*.json`), `desktop-crash-analysis.md`, and `diagnostics/` (copied third-party extension source, GNOME logs/coredumps, one-off OOM parser) — exact destination (delete vs. move outside the repo) is an open decision, see Design.
- Add regression tests for the multi-driver `tm2119-cu-fix` paths above (missing payload, missing driver, restore with missing payload), which currently have no coverage.
- Baseline first: the current uncommitted worktree (real fixes: `graphical.target` ordering, battery-aware EPP preserve, EC profile verification, `systemctl reenable`, plus untracked `tests/test_install.py`) should be committed as the baseline before this change is applied, so fixes are reviewable as their own diff.

Out of scope for this change (proposed, pending decision): deeper refactor — removing dead ACPI methods (`\ASSA`/`\AADP`), deduplicating profile metadata across Python/GNOME extension/README, redesigning or removing the undocumented `apply` CLI command, daemon cold-start handling, SSDT refresh, real Python packaging, and CI/lint setup.

## Capabilities

### New Capabilities

- `radv-cu-fix`: contract for `tm2119-cu-fix check|fix|restore` across every installed RADV driver (64-bit and i686) — affected-topology detection, per-driver patch verification, non-zero exit on any skipped/unpatched driver, and rollback semantics when payloads or backups are missing.
- `power-profile-sync`: contract for Fn+K hotkey handling in the daemon — a hotkey press is only applied/announced once the firmware STNM value has actually changed; an event without an STNM change produces no re-application and no OSD.

### Modified Capabilities

- None. There are no pre-existing specs (`openspec/specs/` is empty after init); profile values and synchronization semantics are unchanged, only the hotkey read timing described above changes.

## Impact

- Code: `scripts/tm2119-cu-fix.sh`, `scripts/build-install-radv-rembrandt.sh`, `install.sh`, `power/tm2119_power/system.py` (daemon hotkey wait only), possibly `acpi/` (checked-in AML), `uninstall.sh` (only if restore semantics change its messaging).
- Tests: `tests/test_cu_fix.py` (new multi-driver cases), `tests/test_power_profile.py` (delayed-STNM hotkey timing), possibly `tests/test_install.py` / `tests/test_radv_package.py` for install hygiene assertions.
- Repo hygiene: removal/archival of untracked junk files listed above (no tracked behaviour depends on them); `.build/` remains gitignored build cache.
- No changes to: profile values or ACPI application semantics (HAC1/STNM/DPTC), PPD patch, GNOME extension behaviour, systemd unit ordering, or supported distros/models. Only *when* the daemon reads STNM after a hotkey event changes.
- Risk: low. The changed exit codes make service startup fail visibly instead of silently when a RADV payload is missing — the intended behaviour, but it will surface as a service failure on machines with a missing i686 payload; mitigation is called out in Design.
