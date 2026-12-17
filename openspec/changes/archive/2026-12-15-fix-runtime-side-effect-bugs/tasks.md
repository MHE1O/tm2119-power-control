# Tasks

## 1. RADV backup and rollback safety

- [x] 1.1 Add an atomic sidecar manifest in the backup directory recording each driver's last installed patched payload hash, and make `fix` classify existing drivers as stock, known patched, or unknown before touching `.stock`; verify with tests for payload upgrade, unknown state, and backup preservation (`tests/test_cu_fix.py`).
- [x] 1.2 Make `restore` roll back known patched payloads (current or recorded) and fail explicitly on unknown hashes while retaining legacy current-payload rollback; verify with restore tests for stock, current patched, older patched, missing payload, and unknown hash.
- [x] 1.3 Document the backup manifest and stricter restore behavior in README/CU-fix docs if covered there; verify documented commands match script output.

## 2. Daemon PPD recovery and hold handling

- [x] 2.1 Track PPD synchronisation state in `PowerDaemonCore`: skip PPD mutations after refresh failure, bypass GNOME manual detection until a successful refresh resynchronises baselines, and clear `_last_error` after successful reconciliation; verify with tests simulating refresh failure followed by recovery and status error clearing.
- [x] 2.2 Release the daemon's own PPD hold before clearing hold tracking in the GNOME manual branch and only clear tracking after confirmed release; verify with a test where a GNOME manual event releases an active hold and an orphaned hold cannot remain.
- [x] 2.3 Make `PPDClient.release_profile` surface or mark uncertain state when post-release refresh fails, and prevent stale `active_profile` from causing skipped writes or false manual detection; verify with an adapter/daemon test injecting a refresh failure after release.
- [x] 2.4 Restrict `SystemBackend.select_profile` PPD fallback to genuinely absent-daemon cases and propagate authorization/validation/daemon errors; verify with tests for daemon rejection vs missing daemon.

## 3. Runtime event wiring, hotkey, and EC recovery

- [x] 3.1 Register PPD/UPower signal receivers and `NameOwnerChanged` handlers before initial reconciliation, refresh and resubscribe UPower line-power paths on owner changes, and mark PPD unavailable with cleared cached holds on PPD disappearance; verify with runtime tests covering receiver registration order, UPower restart/path addition, and PPD owner loss.
- [x] 3.2 Make `check_hotkey_wait` expire at the deadline even when `get_stnm()` raises, stopping the hotkey timer and resuming EC polling; verify with a test where reads raise past the deadline.
- [x] 3.3 Reconcile policy on the first successful EC STNM read after a startup read failure; verify with a daemon test that startup ACPI failure followed by recovery applies policy.

## 4. Side-effect controllers and migration

- [x] 4.1 Make `parse_gdctl_show` parse only the built-in monitor block and the logical monitor containing its connector; verify with a multi-monitor fixture asserting connector, mode, and layout selection.
- [x] 4.2 Use tri-state Xray timer checks (missing/present/error), retry errors with pending/error state, and recheck/invalidate cached active overrides when the base unit disappears; verify with tests for removed timer and transient `systemctl` failure.
- [x] 4.3 Set pending/error on brightness read failures, match USB entries by sysfs name and device ID, and refuse PPD action mutation when prior state cannot be saved; verify with focused controller tests for each failure path.
- [x] 4.4 Make brightness/USB/xray/refresh `restore_saved_state` report failure when entries or operations remain, and pass the resolved desktop UID into uninstall refresh restoration; verify with tests asserting false return/remaining state on partial failures and correct runner uid.
- [x] 4.5 Return loaded existing config from `migrate_auto_power_settings` when no extension files are present; verify with a migration test using a custom config.

## 5. Uninstall, install, ACPI, and OSD extension handling

- [x] 5.1 Track restoration success in `ConflictMigration.uninstall()` and `uninstall.sh`; on any failure report non-zero and preserve runtime/conflict state plus RADV backup/helper for retry, deleting them only after verified success; verify with migration/shell tests for failed restore and retry.
- [x] 5.2 Resolve the desktop user from `/etc/tm2119-power/desktop-user` in `uninstall.sh` when `SUDO_USER`/`logname` is unavailable or wrong, and use it for UID/home/extension cleanup; verify with a shell test or scripted environment with empty SUDO_USER.
- [x] 5.3 Preserve/recreate the fallback `acpi_call.ko`, track all installed custom kernel module paths, and remove `table/tm2119/aml` before rmdir on uninstall; verify with install/uninstall script tests and fixture assertions.
- [x] 5.4 Guard `gnome-extensions enable` failure in `install-power-osd.sh` so first-install startup does not abort and the login-needed message remains; verify with a test where enable returns non-zero and the script continues.

## 6. Extension preferences UI

- [x] 6.1 In `prefs.js`, surface an error and revert/reload controls when saving while policy failed to load, and use empty entry values with guidance rendered as descriptive text instead of placeholder values; verify with JS syntax/source tests plus prefs behavior assertions.

## 7. Integration verification

- [x] 7.1 Run the project Python unit test suite (`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests`) and shell syntax checks (`bash -n` for modified scripts), confirming failures are only the known environment permission errors.

## Workflow follow-up

- Archive the change after implementation and project review requirements are satisfied.
- Verify the archived result with `openspec validate --strict`.
