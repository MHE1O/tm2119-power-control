# Design

## Context

See `proposal.md` for why. The fix spans the daemon state machine, D-Bus adapters/runtime wiring, side-effect controllers, migration/uninstall, RADV helper, shell/installer scripts, and the preferences UI. Public policy keys, profile names, CLI commands, D-Bus API methods, and firmware/OSD contracts remain unchanged.

## Goals / Non-Goals

**Goals:**
- Make failure and recovery paths deterministic: no false manual detections, no orphaned PPD holds, no permanently stale side effects, and no spinning timers.
- Preserve recovery data whenever restoration cannot be verified.
- Prevent upgrade paths from destroying the RADV stock backup or misreporting rollback state.
- Surface failures in the preferences UI instead of silently dropping edits.

**Non-Goals:**
- No new policy settings, CLI flags, D-Bus methods, or notification mechanisms.
- No redesign of PPD hold semantics, activity detection heuristics, or ACPI SSDT behavior.
- No automatic recovery of already-destroyed backups from previous installs.

## Decisions

### Daemon PPD state synchronisation

Add an explicit `ppd_synced`/baseline-invalid flag to `PowerDaemonCore`. When a reconcile starts and `ppd.refresh()` raises, set the flag, skip the entire PPD mutation block in `_apply_decision`, and schedule a retry (e.g. via `schedule_reconcile` or the existing side-effect/retry timer). While the flag is set, `_detect_gnome_manual()` is bypassed. On the first successful refresh, refresh `_prev_active_profile`, `_prev_own_hold`, and `_prev_external_holds` from the newly read PPD state before evaluating policy and clear the flag. Clear `_last_error` at the end of a reconcile where no PPD/hardware error was recorded.

In `_apply_decision`'s manual GNOME branch, release the own hold before calling `clear_own_hold_tracking()`/clearing `engine.own_hold_active`. Treat a `release_profile()` return of `False` as not released and leave tracking intact so a later reconcile can retry. In `PPDClient.release_profile`, stop swallowing post-release `refresh()` exceptions: mark `state.active_profile` unknown (or propagate) so the daemon does not assume PPD returned to a specific base.

### Runtime event wiring

In `daemon_runtime.run_daemon`, register the PPD/UPower `PropertiesChanged` receivers and `NameOwnerChanged` handlers before `core.initialize()`. Add a reusable `subscribe_upower(path)` tracking set and re-subscribe all current `line_power_paths` after every UPower refresh/owner acquisition. On UPower `NameOwnerChanged` with a new owner, call `core.upower.refresh()`, update subscriptions, and request a reconcile. On PPD owner loss, mark `core.ppd_available = False`, clear engine own-hold/external-hold state and cached PPD state, and request a reconcile; the existing PPD restart timeout reconnects when PPD returns.

### Hotkey wait and EC recovery

`check_hotkey_wait()` checks the deadline before and after the STNM read, including in a `finally`/exception path, so exceptions cannot keep `_pending_hotkey` alive. `poll_ec()` treats the first supported STNM read after `_last_stnm is None` as a baseline recovery: set `_last_effective`/last STNM and call `reconcile(reason="ec-initial")`.

### CLI fallback

`SystemBackend.select_profile()` checks `name_has_owner()` first. Only absence of the daemon (or `ServiceUnknown`/`NameHasNoOwner` before a successful call) triggers `set_gnome_profile()`. All other D-Bus/daemon exceptions propagate to the caller.

### Side-effect controllers

- `parse_gdctl_show()` tracks the section (monitor vs logical monitor) and parses mode/layout fields only for the built-in monitor block and the logical-monitor block that references its connector.
- `XrayTimerController` uses a tri-state check: confirmed missing (unit-not-found), present, or command error. Command errors set `pending`/`error` and do not mutate or settle. Recheck timer existence before trusting a cached active override; only settle after successful cleanup/reload.
- `BrightnessController` sets `pending`/`error` on unreadable backlight devices as well as write failures.
- `UsbAutosuspendController` matches an existing saved entry only when both sysfs name and `id` match; otherwise treat it as a new device with its own original control value.
- `PpdActionController` refuses to mutate the action if saving the initial prior state in `conflict_store` fails; set pending/error for retry.
- `restore_saved_state()` methods return `False` when any entries remain or failures occur.

### Uninstall and migration state retention

`ConflictMigration._restore_side_effects()` returns a success flag along with messages. `uninstall()` tracks failures across falcond, extension, GSD, PPD action, and side-effect restoration; only deletes `runtime_state.json`/`conflict_state.json`/config when all recorded restorations succeed. On any failure it reports the failure and exits non-zero, leaving state for a retry. Pass `desktop_uid` into `GdctlRunner`. Resolve the desktop user from `/etc/tm2119-power/desktop-user` in `uninstall.sh` when `desktop_user()` yields no valid user, before computing `USER_HOME`, `USER_UID`, and `AUTO_POWER_EXT_DIR`.

`uninstall.sh` only deletes `/var/lib/tm2119-power` and the RADV helper/payload after a verified successful restore; otherwise it preserves recovery artifacts and exits non-zero. Track custom ACPI modules as a list (or remove all matching `/lib/modules/*/extra/acpi_call.ko`), keep/recreate `/usr/local/lib/tm2119-power/acpi_call.ko`, and remove `table/tm2119/aml` before `rmdir`. `install-power-osd.sh` treats a failed `gnome-extensions enable` as a warning and continues.

### RADV hash manifest

Store a small sidecar manifest in the backup directory mapping driver path to the last payload hash installed by `tm2119-cu-fix`. In `fix()`:
- current hash matches existing backup hash or recorded last-patched hash: update driver, preserve stock backup; update manifest when upgrading from known patched.
- current hash matches current payload: already patched, record hash if absent.
- otherwise (unknown): fail that driver without touching the backup.

In `restore()`: stock only when hash equals backup; rollback when hash equals current payload or a recorded patched hash and backup exists and differs; otherwise explicit verification failure. Manifest writes are atomic (temp + rename) and tolerate missing manifest by falling back to existing backup/current-payload comparison (old installs).

### Preferences UI

When `_policy` is null, `_save()` shows an error toast and reloads/reverts the control instead of returning silently. `_entry()` uses an empty entry value; guidance goes into an `Adw.ActionRow`/group description (or tooltip) rather than `set_text()`.

## Risks / Trade-offs

- Rechecking the Xray timer on every reconcile adds one `systemctl cat` when settled; acceptable for correctness, and can be scoped to battery-active or pending states if needed.
- Skipping PPD mutations during refresh failure delays policy application until recovery; the retry timer bounds the delay and avoids corrupting state.
- Requiring a recorded patched hash in `tm2119-cu-fix` changes uninstall behavior on pre-existing installs without a manifest; restore must continue to handle the legacy case where driver matches current payload and backup differs.
- Preserving state/backups on failed uninstall means a subsequent install/uninstall must handle already-present state idempotently; existing migration already loads maps and overwrites keys, so tests should cover retry paths.
