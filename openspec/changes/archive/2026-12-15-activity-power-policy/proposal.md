# Proposal

## Why

On this TM2119 the battery is degraded to 43.803 of 56 Wh (78.2%), and the system still draws ~11.4–12.0 W at desktop idle in `power-saver` even though PPD has already set `power` EPP, `powersave` governor, and CPU boost off. GPU DPM is left in a high state (measured GPU PPT ~4.2–8.5 W on the 2880x1800 90 Hz OLED), the daemon polls PPD through a new `gdbus` process and ACPI every 0.5 s, and three writers compete for the profile.

The visible Steam bug comes from that conflict: `falcond` applies `performance` on game launch and restores a stale saved `power-saver` snapshot on exit, ignoring that the user selected `balanced` and that the laptop is charging. The `auto-power-profile` GNOME extension independently owns AC/battery switching, so one policy owner is needed instead of three.

The user wants a measurable battery-life improvement with a target of reaching Omarchy's ~5 W idle figure where possible, and an extensive measurement proving what is or is not reachable under GNOME if 5 W is impossible.

## What Changes

- Extend `tm2119-power-profile` into the single automatic power-policy owner:
  - default AC `balanced` and battery `power-saver`; manual choices from Fn+K/Quick Settings/CLI take precedence (CLI and Fn+K selections are recorded even when a profile is already held; selecting the already-effective held profile in Quick Settings is a PPD no-op) and are not remembered across power-source changes by default (`remember-user-profile` stays configurable);
  - detect native and Flatpak Steam games only; on AC hold `performance`, on battery leave the current base/manual profile untouched; react to plug/unplug during a game; ignore Steam client/helper and Proton system-helper processes;
  - respect PPD holds from other programs and restore the current base profile on game exit rather than a stale snapshot;
  - remove weak-adapter protection from scope;
  - enforce a daemon-owned 20% low-battery `power-saver` override that clears only when AC connects; at/below 20% during a game, show OSD warning only and apply `power-saver` after the game exits unless the user manually picked another profile; a manual choice wins for the rest of that discharge until AC is connected;
  - keep configured performance-apps support: configured desktop apps select `performance` on AC and leave battery/base profiles unchanged;
  - keep both idle and screensaver inhibition during games;
  - keep Fn+K, GNOME Quick Settings, CLI, and existing OSD behavior unchanged, adding an OSD warning method for low battery; OSD-only notifications (no desktop notifications).
- Add the requested battery-saving side effects with safe restoration:
  - switch the built-in display to 60 Hz on battery and restore the prior mode on AC (opt-in, default off to avoid the screen blank during mode switch);
  - add a configurable battery brightness cap that is **off by default**;
  - enable USB autosuspend on battery for a configurable safe whitelist, defaulting to the SD card reader and Logitech receiver even behind an active hub, without suspending hubs/AV adapter/unlisted input devices;
  - slow `xray-failover.timer` from 15 s to 30 s on battery (configurable) while preserving failover, restoring the base timer on AC;
  - restore all side effects on AC, automatic-policy disable, service stop, and uninstall; Wi-Fi powersave and background-app management remain out of scope.
- Add a settings UI to the existing `xiaomi-power-osd@mhe10` extension covering all policy settings, status, and a master automatic-policy toggle; changes apply live and persist in system policy config. Existing OSD behavior stays unchanged.
- Disable conflicting automation while preserving existing features and making changes update/upgrade resistant:
  - record prior state once; stop/disable/mask `falcond.service` and port its effective game-profile/idle-inhibit behavior;
  - migrate the `auto-power-profile` extension settings, disable the extension while keeping it installed, and restore on uninstall;
  - disable GNOME Settings Daemon's low-battery profile automation while installed and restore it on uninstall;
  - make PPD's supported `amdgpu_dpm` action an opt-in settings-UI toggle (default off because forcing GPU clocks low in power-saver makes desktop/browser compositing laggy; reset a forced low GPU DPM level to auto when disabling, restored to prior state when automatic policy or its toggle is off) and restore its prior state on uninstall;
  - preserve existing policy config and original conflict/action state across reinstall/upgrades, keep masks/drop-ins in `/etc`, and have the service reassert runtime side effects after updates/restarts.
- Update status output and documentation for policy state, side-effect state, conflict migration, and the 5 W measurement/verification procedure.

## Capabilities

### New Capabilities

- `activity-power-policy`: runtime automatic profile selection, manual overrides, Steam/performance-app activity, low-battery rules, PPD holds, idle inhibition, side-effect power management, extension settings UI, and event-driven synchronization.
- `power-policy-installation`: installer/uninstaller contract for conflict migration, GSD low-battery configuration, PPD GPU DPM action, extension UI integration, update/upgrade resilience, and restoration of prior state.

### Modified Capabilities

- None. The existing `power-profile-sync` Fn+K contract and `radv-cu-fix` contract remain unchanged.

## Impact

- Affected code: `power/tm2119_power/` (`system.py`, `cli.py`, and new policy, activity, side-effect, and settings modules), `systemd/tm2119-power-profile.service`, `install.sh`, `uninstall.sh`, `scripts/common.sh`, `gnome-extension/xiaomi-power-osd@mhe10/` (new preferences UI/metadata support), a polkit action for live settings, `README.md`, and tests.
- Runtime dependencies add Python D-Bus/GLib bindings for event-driven PPD/UPower handling; `gdbus`/`powerprofilesctl` remain available for compatibility.
- System-level behavior: installer masks falcond, disables auto-power-profile and GSD low-battery automation, migrates settings (reporting ignored legacy settings), leaves PPD's `amdgpu_dpm` action at its recorded state unless `amdgpu_dpm_enabled` is enabled (default off), reloads system D-Bus policy, and installs the extension prefs/polkit integration scoped to the desktop user; uninstaller restores recorded prior states and managed side effects even when the service is stopped. No changes to the PPD patch, ACPI runtime, firmware profile table, RADV fix, or Xray service implementation.
- Measured target: attempt to reach ~5 W idle after changes; measure normal and controlled configurations (background apps closed, cautious temporary screen/refresh variations) and report component-by-component proof if 5 W is unreachable. Wi-Fi powersave, browser/Steam/Vesktop background load, and the OLED brightness setting itself (unless the optional cap is enabled) are not managed.
