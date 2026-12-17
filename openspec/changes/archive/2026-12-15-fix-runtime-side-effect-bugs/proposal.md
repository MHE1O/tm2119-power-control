# Proposal

## Why

A read-only audit of the daemon, side-effect controllers, installers, migration, RADV helper, and extension preferences found failure-handling and state-restoration paths that can corrupt policy state, leave managed system settings applied, or destroy the saved state needed to recover them. These are correctness and data-loss bugs in existing behavior rather than new features.

## What Changes

- Harden daemon PPD reconciliation: skip PPD mutations when a refresh failed, resynchronise baselines after PPD recovery, fix GNOME manual hold-cookie ordering, handle `release_profile()` refresh failure, clear `last_error` after recovery, and reconcile on the first successful EC read after startup failure.
- Fix runtime event wiring: register PPD/UPower receivers before initial reconciliation, handle UPower refresh and `NameOwnerChanged`, resubscribe line-power paths, and mark PPD unavailable (clearing stale cached hold state) when its bus owner disappears.
- Fix Fn+K wait expiry when `get_stnm()` raises so the hotkey timer cannot spin forever and block EC polling.
- Restrict `SystemBackend.select_profile()` fallback to genuinely absent daemon cases; propagate authorization, validation, and daemon errors.
- Harden side-effect controllers: block-scoped `gdctl` parsing for the built-in monitor, tri-state Xray timer detection and cache invalidation, pending/error handling for brightness read failures, USB entry matching by device ID, and refusing PPD action mutation when prior state cannot be persisted.
- Preserve recovery state on uninstall/restore failures: return accurate restore results, keep runtime/conflict state and RADV backup when restoration fails, use the recorded desktop user and UID, and clean ACPI configfs table files before removal. Track custom ACPI modules without dropping the fallback module or old kernel paths.
- Fix RADV upgrade/rollback safety: record the last installed patched payload hash so `fix()` never overwrites the stock backup with an older patched build, and make `restore()` fail on unverifiable driver hashes instead of claiming stock is in place.
- Fix extension preferences UI feedback: surface saves attempted while policy loading failed and use empty entry values with proper guidance descriptions instead of placeholder text as values.
- Guard OSD extension enable failure during installation so a running GNOME Shell that has not scanned a newly copied extension does not abort installation.

## Capabilities

### Modified Capabilities

- `activity-power-policy`: daemon reconciliation recovery, event-driven PPD/UPower synchronization, side-effect cache/restore correctness, managed side-effect restoration, and extension settings UI failure handling.
- `power-profile-sync`: bounded Fn+K wait must expire even when EC STNM polling raises, preserving EC-only polling.
- `power-policy-installation`: uninstall/restore failure preservation, desktop-user resolution, ACPI module/table cleanup, and install resilience when enabling the OSD extension.
- `radv-cu-fix`: stock-backup integrity across patched payload upgrades and hash-verified rollback that refuses unverifiable driver state.

## Impact

Affected code is localized to `power/tm2119_power/{daemon,daemon_runtime,adapters,system,side_effects,migration}.py`, `scripts/tm2119-cu-fix.sh`, `scripts/install-power-osd.sh`, `install.sh`, `uninstall.sh`, and `gnome-extension/xiaomi-power-osd@mhe10/prefs.js`. No public configuration keys or CLI commands are removed. Existing policy, firmware, D-Bus, and extension contracts are preserved.
