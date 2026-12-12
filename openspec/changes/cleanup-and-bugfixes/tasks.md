# Tasks

## 1. Baseline and archive

- [x] 1.1 Owner reviews and commits the pre-existing WIP (+317/-94 across 10 files, plus untracked `tests/test_install.py`) as its own baseline commit, before any change-local edits; verify `git status` then shows only untracked junk, `.build/`, and this OpenSpec change.
- [x] 1.2 Move `session-*.json`, `desktop-crash-analysis.md`, and `diagnostics/` (≈4.7M total) to an archive directory outside the repo (default assumption: sibling `../tm2119-power-control-archive/`; delete-outright is the alternative pending owner confirmation); verify the three paths are absent from the repo, present in the archive, and `git status` is clean of them.

## 2. tm2119-cu-fix contract

- [x] 2.1 Make `fix` aggregate per-driver status: process every driver, then exit non-zero if any affected driver was skipped (e.g. missing payload), per `specs/radv-cu-fix/spec.md`; verify in a sandbox fixture that a mixed patched/skipped run exits non-zero while still patching the available driver.
- [x] 2.2 Make `restore` decide purely by hash (driver == backup → stock no-op; driver == payload with differing backup → verified rollback; payload missing and driver != backup → explicit failure); verify all three branches in sandbox fixtures.
- [x] 2.3 Make a nonexistent explicitly-configured driver report "not found" and exit non-zero in `check`/`fix`/`restore`; verify with a configured missing path.
- [x] 2.4 Add regression tests to `tests/test_cu_fix.py` for 2.1–2.3 and per-driver `check` reporting; verify `python3 -m unittest tests.test_cu_fix`-equivalent discovery passes.

## 3. Install and build hygiene

- [x] 3.1 Compile the SSDT to `.build/tm2119-runtime.aml` in `install.sh` instead of into `acpi/`, install from `.build/`, and remove the checked-in `acpi/tm2119-runtime.aml`; verify `bash -n install.sh`, a fresh `iasl` compile succeeds, and no tracked file is modified by the compile step.
- [x] 3.2 Download the Mesa archive to a temporary file, verify its SHA-256, then rename into place; on checksum failure delete the partial archive and fail with a retry instruction; verify staging test still passes and a corrupt cached archive is replaced rather than failing forever.
- [x] 3.3 Distinguish intentional i686 skip (`--no-i686`/`TM2119_BUILD_I686=0`: remove stale i686 payload) from attempted-but-failed i686 build (keep previous payload only with a loud version-mismatch warning); verify staging tests cover both branches.
- [x] 3.4 Install only `*.py` from `power/tm2119_power/` (no `__pycache__`); verify `install.sh` contains no `cp -a` of the package directory and a staged install contains no `*.pyc`.
- [x] 3.5 Extend `tests/test_radv_package.py`/`tests/test_install.py` assertions for 3.1–3.4; verify the full test discovery passes.

## 4. Documentation

- [x] 4.1 Update README install/uninstall/cu-fix sections for the new exit-code semantics, missing-payload recovery command, and AML build location; verify every command and path named in the updated sections exists in the scripts.

## 5. Fn+K hotkey timing

- [x] 5.1 Replace the fixed `time.sleep(0.55)` + single STNM read in the daemon WMI path (`power/tm2119_power/system.py`) with bounded polling until STNM differs from `last_stnm`; on timeout with no change, skip `handle_hotkey` entirely (no re-apply, no OSD), per `specs/power-profile-sync/spec.md` and Design Decision 8; verify with a simulated EC whose STNM settles after 0.8s that the *new* profile is applied/announced once, not the previous one.
- [x] 5.2 Add regression tests (simulated delayed-STNM and unchanged-STNM cases) to `tests/test_power_profile.py` or `tests/test_install.py`; verify the new tests pass and fail against the old fixed-sleep logic.

## 6. Integration verification

- [x] 6.1 Run the full suite (`python3 -m unittest discover -s tests`) and confirm all tests pass.
- [x] 6.2 On a TM2119 machine, re-run `./install.sh` and confirm `tm2119-cu-fix check` exits 0, `systemctl is-active tm2119-power-profile.service power-profiles-daemon.service` is active, `tm2119-power-profile status` is consistent across GNOME/EC/DPTC/EPP, and repeated Fn+K presses each advance the profile exactly once with no same-profile OSD repeat.
- [x] 6.3 In a staging/sandbox environment (not by removing live payloads), confirm a missing payload makes `fix` exit non-zero with the payload named, matching the service-start scenario in the spec.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
- Verify the archived result (main `radv-cu-fix` and `power-profile-sync` specs created under `openspec/specs/`).
