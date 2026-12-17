# Design

## Context

See `proposal.md` for the observed battery/GPU/daemon figures and the Steam-exit bug.

Confirmed constraints and user preferences:

- `tm2119-power-profile.service` is the only process that may automatically write the TM2119 ACPI `HAC1`/EC path (`\APPL`, STNM, DPTC); the existing root CLI `apply` remains an explicit maintenance escape hatch outside automatic policy. PPD remains the owner of CPU EPP/governor and GPU actions.
- The PPD patch must keep `platform_profile` disabled and must keep skipping boost writes. No firmware/ACPI/RADV behavior changes in this work.
- PPD 0.30 exposes `ActiveProfile` as a read/write D-Bus property (there is no `SetActiveProfile` method; `powerprofilesctl set` writes the property); `HoldProfile` accepts only `performance` or `power-saver`; `power-saver` wins when multiple holds exist; writing a different `ActiveProfile` releases all holds and updates the selected base profile; releasing the last hold restores the selected base profile. PPD returns early without releasing holds or emitting a signal when the requested profile equals the current effective profile. `ActiveProfileHolds` entries expose only `ApplicationId`, `Profile`, and `Reason` (no cookie); PPD releases a hold automatically when its requester's bus connection disappears.
- `falcond`'s effective behavior on this hardware is game profile switching plus idle/screensaver inhibition; its vcache/SCX/DMEM/split-lock paths are unset, unavailable, or failing. Its stale restore snapshot is the source of the Steam-exit eco bug.
- `auto-power-profile@dmy3k.github.io` currently configures AC `balanced`, battery `power-saver`, `remember-user-profile=false`, empty performance-apps, and weak-adapter protection off. Weak-adapter protection is removed from this project's scope.
- `amdgpu_dpm` is a supported opt-in PPD action that sets `power_dpm_force_performance_level=low` in `power-saver` and `auto` otherwise; `low` pins the Rembrandt GPU to its minimum clocks (observed 200 MHz SCLK / 400 MHz MCLK with 100% GPU busy at 2880x1800@90 Hz), making desktop/browser compositing laggy. It is therefore disabled by default and only opt-in; PPD does not reset the sysfs value when the action is disabled, so the daemon resets a forced `low` level to `auto` on disable/stop/uninstall. `amdgpu_panel_power` is unavailable here because the kernel connector exposes no `panel_power_savings`.
- The built-in panel exposes both `2880x1800@90.001` and `2880x1800@60.001` modes (`gdctl show --modes`), so refresh-rate management is viable. GNOME displays it through `gdctl`/Mutter DisplayConfig on the Wayland session.
- USB topology: the Logitech Nano Receiver (`046d:c52f`) sits behind the active USB 2.1 hub (`05e3:0610`); the SD card reader (`05e3:0749`) sits behind the USB 3.1 hub (`05e3:0626`); the AV adapter (`343c:0000`) is a separate device. Hubs, AV adapter, and unlisted input devices are not suspended by default.
- `xray-failover.timer` is a systemd timer in `/etc/systemd/system/` with 15 s `OnUnitActiveSec`; the user chose 30 s on battery while preserving failover.
- Python `dbus` and `gi` are available on this machine but are not yet installed as project dependencies. The user asked for the most effective and robust implementation; add those packages and use native D-Bus/GLib rather than shell polling.
- The user's success target is ~5 W idle where possible, with extensive measurement proving the achievable floor if 5 W is unreachable under GNOME.

## Goals / Non-Goals

**Goals:**

- One automatic policy owner; the service is the sole automatic hardware writer, with the existing root CLI `apply` retained as an explicit maintenance escape hatch. No competing daemon or GNOME extension changes PPD.
- Use PPD holds for AC-only game/performance-app overrides so manual choices, AC/battery changes, and external holds compose instead of racing.
- Implement the requested low-battery, side-effect power-management, extension settings UI, and notification preferences exactly.
- Make idle behavior event-driven and keep EC polling only where a signal cannot exist.
- Preserve Fn+K, Quick Settings, CLI, OSD, low-battery behavior, and existing auto-power-profile settings while migrating away from conflicting writers.
- Keep settings, masks, drop-ins, and runtime reconciliation resistant to system/package upgrades and reinstalls.
- Measure and prove the idle power outcome, including whether ~5 W is reachable.

**Non-Goals:**

- Not changing the PPD patch, firmware profile limits, boost ownership, ACPI runtime SSDT, or RADV correction.
- Not implementing weak-adapter protection (removed), Lutris/Heroic/Bottles auto-detection (Steam only; use performance-apps for other apps), Wi-Fi powersave management, desktop notifications, or automatic management of background browsers/apps.
- Not changing the existing `ShowProfile` OSD behavior; prefs UI and a new `ShowWarning` method are additive.
- Not porting falcond features that are unavailable or ineffective on this system (`scx`, vcache, DMEM protection, split-lock mitigation).
- Not permanently changing user brightness/display/USB/xray settings outside the configured automatic toggles; all temporary measurement variations are restored.

## Decisions

### 1. Extend the existing daemon and expose a settings API

Put policy, activity, side effects, and D-Bus integration inside the existing `tm2119-power-profile.service`. Keep the CLI `set`/`cycle` path selecting through the running daemon's D-Bus API (falling back to PPD when the service is stopped) rather than writing hardware directly, so manual selections are recorded even when PPD no-ops. The CLI `apply` command stays an explicit root maintenance escape hatch outside automatic policy; with the daemon running, its EC polling treats the resulting STNM change as a manual selection.

Config lives in `/etc/tm2119-power/policy.conf` (root-owned, atomically written); runtime status in `/run/tm2119-power/state.json`; original runtime side-effect values in `/var/lib/tm2119-power/runtime-state.json`; original conflict/action states in `/var/lib/tm2119-power/conflict-state.json`. The daemon exports a system D-Bus interface (`org.tm2119.PowerPolicy` at `/org/tm2119/PowerPolicy`) with `GetPolicy`, `SetPolicy`, `GetStatus`, and `SelectProfile` methods for the extension prefs UI and CLI manual selection. A polkit action (`org.tm2119.power-policy.modify`) with a rule scoped to the installer's desktop user authorizes changes; the daemon validates every key/type/range again and applies changes live without restarting. The config file remains a root-editable fallback. The extension's existing session-bus `org.tm2119.PowerProfile.ShowProfile` OSD contract is unchanged, and a new additive `ShowWarning(title, body)` method renders low-battery warnings.

- Rationale: avoids a second daemon and avoids user-writable config files being consumed by root. Storing system policy in `/etc` plus a system D-Bus API gives the requested extension UI without breaking existing interaction.

### 2. PPD holds for AC-only activity overrides

- Manual base profile: AC `balanced`, battery `power-saver` defaults; manual selections from Fn+K/Quick Settings/CLI and EC-only STNM changes update the base for the current power state. `remember-user-profile` defaults off; when on it persists the configured profile for that state; when off the manual base still survives a service restart while the power source is unchanged (stored with the power state in runtime state) and clears on a power-source transition or boot.
- Steam game on AC: acquire one service PPD hold `HoldProfile("performance", "Steam game active", "tm2119-power-profile")`; on battery do NOT acquire a game hold and leave the current base/manual profile untouched. A power-source transition while a game is active adds/removes the AC hold accordingly (unplug -> battery base; plug -> performance).
- Performance apps follow the same AC-only rule with a fixed `performance` hold on AC; on battery leave the base/manual profile untouched. An empty list disables the override.
- Manual user change while an AC hold is active: writing a different PPD `ActiveProfile` property releases holds; record the new base for the current power state and suppress re-acquiring the hold for the current activity set until activity ends (next game/app activation can re-trigger). PPD returns early without releasing holds or emitting a signal when the requested profile already equals the effective profile; Fn+K (observed through EC) and CLI selections (sent through the daemon's `SelectProfile` method) are still recorded by the daemon, while selecting the already-effective held profile in GNOME Quick Settings is an unavoidable PPD no-op that does not change the stored base. Do not fight the user in a loop.
- Base-policy changes during an active hold: do not write `ActiveProfile` while holds exist because it would release all holds including other programs' holds; keep the desired base pending and reconcile after holds clear (or only when the service owns no hold and desired differs). When an external hold releases, PPD may briefly restore its stale selected base; coalesce that signal and reconcile to the pending base/activity in the same idle pass without applying hardware or OSD for the transient base.
- External holds: when PPD `ActiveProfileHolds` contains a hold not owned by this service (identify owned holds by `ApplicationId` `tm2119-power-profile` and tracked state because cookies are not exposed), treat its effective profile change as programmatic, apply hardware/OSD, and never record it as a manual base selection. PPD automatically releases a hold when the requesting bus connection disappears. Release of an external hold reconciles to the pending base/game profile.
- An EC-only STNM change observed without a hotkey is treated as a manual selection for the current power state (apply once, announce once, persist only when `remember-user-profile` is enabled), preserving the existing `power-profile-sync` contract.
- Coalesce all PPD `PropertiesChanged` notifications into one idle reconciliation; suppress self-originated events; apply hardware and show OSD only when the effective profile changes.

### 3. Low-battery state machine

Maintain explicit state separate from the base profile:

- Low-battery rule is configurable (enabled by default) with `low_battery_threshold=20` (configurable, default 20); active only on battery with automatic policy enabled.
- When battery <= threshold on battery: if a game is active, do not change the profile; show a single OSD warning through the extension's new `ShowWarning(title, body)` session-bus method (the updated extension is required; no fallback) and set `low_battery_pending_after_game`. When no game is active and no manual exception is set, apply `power-saver`. The game behavior is fixed to this warn-then-apply rule and is not user-configurable.
- When the game exits while still <= threshold and no manual exception is set: apply `power-saver` immediately.
- Manual choice at <= threshold on battery: allow the selected profile, set `manual_during_low_battery=True`, and clear the override for the rest of that discharge. Do not re-apply low-battery override until AC has been connected and the laptop is later unplugged at/below the threshold (at which point the exception resets).
- On AC connect: clear the low-battery override, pending flag, and manual exception; evaluate AC policy normally. If unplugged later at <= threshold, re-arm the override.
- If automatic policy is disabled while the low-battery override is active, leave the current effective profile unchanged, release automatic holds/inhibitions, and restore managed side effects; manual controls take over.
- GNOME Settings Daemon's `power-saver-profile-on-low-battery` is set false by the installer and restored on uninstall so there are not two competing low-battery rules. External PPD holds are still respected and can override game performance if present.
- Low-battery warnings and profile transitions use OSD only; no desktop notifications.

### 4. Activity detection through Steam scopes and systemd app scopes

- Discover native and Flatpak Steam scopes under `/sys/fs/cgroup/user.slice/user-*/user@*/app.slice/` with case-insensitive patterns matching `app-gnome-steam-*.scope` and `app-flatpak-com.valvesoftware.Steam-*.scope`; read `cgroup.procs` instead of scanning every process. When no Steam-named scope is present, fall back to scanning user app-slice scopes/PIDs for the same Steam markers so Steam launched from a terminal or other scope is still detected.
- A PID counts as a Steam game when its environment contains a numeric `SteamAppId` or `SteamGameId` (above 0) or its command line contains `SteamLaunch AppId=`; exclude Steam client/helper and Proton system-helper names from falcond's process list (embedded/configurable). Track active app IDs for status. Hold AC performance through a configurable 3 s grace period so process handoff does not flicker.
- Performance apps: match configured desktop application IDs against exact app IDs in systemd user app-slice scope names (for example `app-flatpak-<app-id>-*.scope`, `app-gnome-<escaped-desktop-id>-*.scope`, and other GNOME-launched app scopes), resolving desktop IDs to candidate scope identifiers via `.desktop` metadata where needed. Counts a running process; an empty list disables scanning; failures to read a desktop file skip that app without failing policy evaluation. Do not use `.desktop` `Exec` basenames (Flatpak exports start with `flatpak run` and wrappers break basename matching).
- Poll interval 2 seconds only for relevant activity; skip activity scanning when automatic policy is disabled and skip performance-apps matching when its list is empty. No helper subprocess per scan.

### 5. Event-driven PPD/UPower integration with a small EC poll

Add `dbus-python` and `PyGObject`/`gi` runtime dependencies and run a GLib main loop:

- Subscribe to PPD `org.freedesktop.DBus.Properties.PropertiesChanged` on the system bus for `ActiveProfile`, `ActiveProfileHolds`, and `PerformanceDegraded`.
- Subscribe to UPower `DisplayDevice` properties and the line-power device's `Online` property; enumerate once with `EnumerateDevices` to find Type=1 line power. Derive `on_battery`, `percentage`, `low_battery` state.
- Use D-Bus property/method calls directly instead of spawning `gdbus` per poll: write PPD's read/write `ActiveProfile` property via `org.freedesktop.DBus.Properties.Set` (there is no `SetActiveProfile` method) and use `HoldProfile`/`ReleaseProfile`. Keep `gdbus` only for rare OSD calls on the desktop user's session bus (`ShowProfile` and `ShowWarning`); reuse existing demotion logic.
- Attach the ACPI generic-netlink listener to the GLib loop. Keep an EC STNM poll timer (2 seconds, configurable) for EC-only changes per the existing `power-profile-sync` contract; hotkey handling keeps the bounded 50 ms STNM wait.
- If D-Bus or a listener is unavailable, log the failure and fall back to a low-frequency poll so the service still starts/applies the initial profile rather than exiting.

### 6. Managed side-effect power settings

Run these while automatic policy is enabled; restore all on AC, automatic-policy disable, service stop, or uninstall, and log failures without blocking profile switching. The daemon installs SIGTERM/SIGINT handlers in the GLib loop to release holds/inhibitions and restore side effects before exit; uninstall also restores directly from `/var/lib/tm2119-power/runtime-state.json` even when the service is already stopped.

- **Refresh rate (default off; opt-in)**: disabled by default because GNOME blanks the screen for 2–3 seconds when switching modes on this panel. When enabled, on battery use `gdctl show --modes` (run as the desktop user with the session bus/Wayland env) to find the same-resolution 60 Hz mode (`2880x1800@60.001` here), save the prior mode, and apply via `gdctl set --logical-monitor --monitor <connector> --mode <mode>` preserving layout/scale/transform; on AC restore the previously recorded mode. Check `gdctl` availability and log/retry when the desktop session is not ready; skip/log when no 60 Hz equivalent or `gdctl` fails; never force an unrelated resolution. Handle mode changes only on state transitions and service start.
- **Brightness cap (default off)**: when enabled, on battery cap `/sys/class/backlight/*/brightness` at `battery_brightness_cap_percent` (default 80%) of `max_brightness` only if current brightness is above the cap; remember the pre-cap value and restore it on AC only if the brightness is still at the cap. When disabled, never touch brightness.
- **USB autosuspend (default on)**: match configured vendor:product IDs (default `046d:c52f,05e3:0749`) in `/sys/bus/usb/devices/*`; on battery set that device's `power/control=auto`, including a receiver behind an active hub, without suspending the hub, AV adapter, or any unlisted device; remember original control values per device and restore on AC/uninstall. If a receiver autosuspend harms input wake behavior, the per-device config can exclude it; test live.
- **Xray timer (default on, 30 s on battery)**: if `xray-failover.timer` exists, write a persistent drop-in `/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf` that clears and sets `OnUnitActiveSec=30s`, run `systemctl daemon-reload` and restart the timer; on AC remove the drop-in and reload/restart so the base unit's interval applies again. Do not modify the base timer file; skip/log when absent. Base timer updates therefore remain effective on AC and the drop-in remains effective on battery.
- **PPD GPU DPM action (opt-in, default off, controlled by policy toggle)**: enable `amdgpu_dpm` via PPD when automatic policy is enabled and the policy toggle is on; restore the recorded prior action state when automatic policy is disabled or the toggle is off, and reassert after PPD/package restarts. When disabling a previously enabled action, reset any forced `low` `power_dpm_force_performance_level` to `auto` because PPD's inactive action does not restore it. Never enable `amdgpu_panel_power` unless a connector exposes `panel_power_savings`.
- **Master automatic-policy toggle**: when disabled, release service activity holds/inhibitions, leave the current effective profile unchanged, stop automatic profile selection, and restore refresh/brightness/USB/xray and `amdgpu_dpm` to their pre-managed/recorded states; manual Fn+K/Quick Settings/CLI and OSD continue. On re-enable, evaluate and apply immediately and re-enable configured `amdgpu_dpm`.

### 7. Extension settings UI

Extend `xiaomi-power-osd@mhe10` with a preferences UI (`prefs.js`, existing metadata compatible) that reads/writes daemon policy through the system D-Bus interface with polkit authorization scoped to the installer's desktop user. Expose all policy settings: master automatic-policy toggle, AC/battery defaults, remember manual, performance-apps list (fixed `performance` hold on AC, battery/base unchanged), low-battery enable/threshold/manual-rule (game behavior fixed per spec, not configurable), refresh 60 Hz toggle, brightness cap enable/percent, USB autosuspend enable/device whitelist, xray timer enable/interval, idle inhibition, and the `amdgpu_dpm` action toggle (opt-in, default off, master-toggle dependent; explained as forcing GPU clocks low and potentially causing lag). Show current status from the daemon. Changes persist atomically and apply live; invalid values show an error and leave policy unchanged. Add a `ShowWarning(title, body)` method to the extension's existing session-bus `org.tm2119.PowerProfile` interface for low-battery warnings; the updated extension is required (no fallback) and existing `ShowProfile` behavior stays unchanged. No desktop notifications are produced; warnings use the new OSD method. Installer installs prefs/polkit/DBus policy files and keeps the extension enabled.

### 8. Installer, upgrade resilience, and uninstall

Use `/etc/tm2119-power/policy.conf` for policy and `/var/lib/tm2119-power/conflict-state.json` for recorded prior states. Install runs as root and restarts/ensures the patched PPD service is running before recording/configuring `amdgpu_dpm`, then starts/restarts the TM2119 service. After installing the system D-Bus policy file, reload/restart the system bus (`dbus-broker`) so `org.tm2119.PowerPolicy` can be owned on first install:

- **falcond**: if `falcond.service` is present, record initial `is-enabled`/`is-active` once, stop, disable, and mask it (`/etc/systemd/system/falcond.service -> /dev/null`); package files remain. An already-recorded original state is never overwritten on reinstall/upgrade. Uninstall removes the mask and restores enabled/active only if previously enabled/active.
- **auto-power-profile**: locate the UUID extension and schema directory for the desktop user; read GSettings values (`ac`, `bat`, `remember-user-profile`, `performance-apps`, `performance-apps-ac`, `performance-apps-bat`) and merge the supported values into TM2119 policy only when the TM2119 config is first created; import the fixed performance-apps list (AC `performance` hold, battery unchanged), report ignored non-default `performance-apps-ac`/`performance-apps-bat` values, and report the removed weak-adapter setting. Record whether enabled originally (once; never overwrite on reinstall), disable it via `gnome-extensions disable` on install/reinstall, keep it installed. Do not import notifications as enabled (notifications are OSD-only).
- **GSD low-battery**: record `org.gnome.settings-daemon.plugins.power power-saver-profile-on-low-battery` for the desktop user, set false; restore recorded value on uninstall.
- **PPD action**: record `amdgpu_dpm` state once; after the patched PPD is running, enable it via `powerprofilesctl configure-action amdgpu_dpm --enable` when automatic policy is on and the action toggle is enabled (toggle default off, so fresh installs keep the recorded prior state, normally disabled); never enable `amdgpu_panel_power` unless a connector exposes `panel_power_savings` (none here). On service start and after PPD/package updates, reassert the action according to automatic-policy and action-toggle state, restoring the recorded prior state when either is off; disable transitions reset a forced `low` GPU DPM level to `auto`. Uninstall restores the originally recorded state and resets a forced `low` level to `auto`.
- **Extension UI packaging**: install prefs.js, metadata updates, extension `ShowWarning` method support, system D-Bus policy file, polkit action, and desktop-user-scoped polkit rule; reload/restart the system bus before starting the service; keep `xiaomi-power-osd@mhe10` enabled. Uninstall removes these new files.
- **Update/upgrade resilience**: preserve existing policy config and original conflict/action records on every rerun; masks live in `/etc/systemd/system`; xray drop-ins live under `/etc/systemd/system/xray-failover.timer.d`; runtime side-effect state lives under `/var/lib/tm2119-power`; service startup reconciles PPD action, refresh/brightness/USB/xray state and restores stale side effects on AC; installer remains idempotent.
- Uninstall stops the service (triggering normal signal cleanup) and then restores managed refresh/brightness/USB/xray side effects and `amdgpu_dpm` directly from `/var/lib/tm2119-power/runtime-state.json` and recorded prior states even if the service was already stopped, removes the xray drop-in, TM2119 policy/conflict/runtime files, prefs/polkit/DBus files, and existing RADV/ACPI/service artifacts; missing recorded items are reported and skipped.

### 9. Hardware restrictions and existing contracts

- Keep `patches/power-profiles-daemon-tm2119.patch` unchanged; do not write `platform_profile` or boost switches.
- Keep `apply_profile` doing `\APPL` verification, DPTC=0 check, and EPP sync that preserves PPD's battery-aware EPP.
- Keep `ProfileController.handle_hotkey`/`handle_gnome_profile` semantics for Fn+K and user GNOME selection, updating only where self-originated events must be suppressed to avoid duplicate OSDs; treat EC-only STNM changes as manual selections for the current power state.
- Extend CLI status with policy and side-effect fields; preserve existing lines/labels. CLI `set`/`cycle` call the daemon's `SelectProfile` D-Bus method when the service runs (falling back to PPD when stopped) so manual selections are recorded even when PPD no-ops; `apply` remains an explicit root maintenance escape hatch outside automatic policy, and the daemon's EC polling treats the resulting STNM change as a manual selection.

### 10. Verification and the 5 W target

Do not claim 5 W without measurements. On the target, measure with a repeatable script and report raw numbers:

1. **Baseline** before changing policy behavior and **after** the implementation under the same normal workload: battery `power_now` average over a 30–60 s idle window, GPU hwmon PPT, `pp_dpm_sclk`, `pp_dpm_force_performance_level`, current refresh, brightness, and daemon CPU/helper activity. Keep brightness/display settings documented.
2. **Normal workload deltas** for each change: `amdgpu_dpm` enabled vs disabled, 60 Hz vs 90 Hz, USB autosuspend on/off, xray timer 15 s vs 30 s, daemon/falcond polling before/after, and extension/settings overhead.
3. **Controlled breakdown**: temporarily close background apps (Brave, Steam/Vesktop, agent/terminal as appropriate), and temporarily test lower brightness and 60 Hz to isolate panel/compositor vs background-app components; restore all temporary settings afterward. Include a low-brightness/low-refresh floor measurement to prove what GNOME+hardware can reach.
4. Document any residual gap from 5 W with measured component magnitudes and names (GNOME Shell/compositor, OLED brightness/refresh, background apps, Wi-Fi powersave off, USB peripherals, timers). If 5 W is reachable, record the exact configuration and verify no stutter or regressions; if not, state the measured floor and the missing contributors without fabricating savings.

## Risks / Trade-offs

- **5 W may be unreachable under GNOME with the current display/background workload**: GPU DPM and timer/daemon changes likely save a few watts, but Omarchy's 5 W may include a lighter compositor and fewer background processes; prove with the component breakdown rather than promising a number.
- **`amdgpu_dpm=low` makes 90 Hz/3.5K compositing laggy**: PPD applies `low` only in `power-saver`, pinning the GPU to minimum clocks; keep the action opt-in and default off via the settings UI toggle and master toggle, measure battery deltas only when explicitly testing, and keep `balanced`/`performance` at `auto`. Disabling a previously enabled action resets a forced `low` level to `auto` because PPD leaves the sysfs value unchanged.
- **Refresh switching via `gdctl` must not corrupt layout/scale**: record and restore the exact logical mode; test on this Wayland session, avoid forcing resolution changes, and log failures without blocking policy.
- **USB autosuspend of a receiver behind a hub may affect input wake or latency**: set only the receiver's device control (not the hub), leave AV/hubs/unlisted devices alone, provide per-device exclusion, and verify mouse/keyboard/wake behavior live.
- **Slowing xray timer to 30 s increases failover detection latency**: keep the service implementation unchanged and configurable; restore base timer on AC/uninstall.
- **Activity detection false positives/negatives**: Steam helper processes can carry game metadata; mitigate with case-insensitive native/Flatpak Steam scope patterns plus user app-slice marker fallback, `SteamAppId`/`SteamGameId`/`SteamLaunch` checks, embedded ignore list, and grace period; performance apps match exact systemd app-scope IDs rather than `.desktop` `Exec` basenames; fixture tests for native, Flatpak, wrapper, and Proton shapes.
- **PPD holds are globally released by a manual profile write, and PPD no-ops when the requested profile equals the effective profile**: there is no `SetActiveProfile` D-Bus method (write the `ActiveProfile` property); a manual selection of the already-effective held profile in GNOME Quick Settings cannot be observed and does not change the base, while CLI (via the daemon's `SelectProfile`) and Fn+K (via EC) are recorded. Defer base updates while external holds exist, identify own holds by `ApplicationId` because cookies are not exposed, coalesce events, and reconcile after holds clear without applying the transient stale selected base; test sequences.
- **New `ShowWarning` method requires the updated extension**: the daemon requires the additive session-bus `ShowWarning(title, body)` method for the low-battery game warning; the installer updates the extension, and a missing method is logged rather than falling back to desktop notifications.
- **Extension UI crosses privilege boundary**: system D-Bus + polkit validation is required; never trust unvalidated user values and never let prefs write root files directly.
- **Upgrade scripts/package updates could reset actions/units**: persist masks/config/drop-ins under `/etc` and `/var/lib`, record original states once, and have the service reassert runtime settings; verify reinstall and PPD restart.
- **Python D-Bus/GI dependency**: add distro packages in `scripts/common.sh`; if imports fail, log clearly and keep tests able to run with fakes.

## Migration Plan

1. Land policy/activity/side-effect modules and tests, plus event-driven daemon and settings D-Bus API.
2. Land extension prefs UI, `ShowWarning` method, system D-Bus/polkit files with the desktop-user rule, and installer/uninstaller conflict + GSD + PPD action + update-resistance handling.
3. On the target run `./install.sh` (sudo/password as needed). It records originals once, migrates auto-power-profile settings (reporting removed/ignored settings), installs/reloads D-Bus policy, disables/masks falcond, disables auto-power-profile and GSD low-battery automation, restarts the patched PPD and leaves `amdgpu_dpm` at its recorded state unless explicitly enabled (default off), installs/enables OSD prefs and `ShowWarning`, and starts `tm2119-power-profile`.
4. Verify profile/activity/low-battery/hold behavior, extension prefs live changes, side-effect restoration, update/reinstall resilience, and the 5 W measurement breakdown.
5. Rollback: run `./uninstall.sh`, restoring recorded service/extension/GSD/PPD-action states plus timer/display/USB/brightness side effects directly from saved runtime state (even if the service was already stopped), and removing TM2119 policy/state/UI/D-Bus/polkit files.
