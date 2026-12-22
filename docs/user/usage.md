# Usage and behavior

This page describes day-to-day use, automatic policy behavior, side effects, and
status output. For configuration keys and the settings UI, see
[`configuration.md`](configuration.md); for architecture, see
[`../architecture/overview.md`](../architecture/overview.md).

## Quick start

Use **Fn+K**, GNOME Quick Settings, the extension settings UI, or the CLI:

```sh
tm2119-power-profile status
tm2119-power-profile set power-saver
tm2119-power-profile set balanced
tm2119-power-profile set performance
tm2119-power-profile cycle
tm2119-power-profile osd balanced
```

`set` and `cycle` select manual profiles through the running daemon's
`org.tm2119.PowerPolicy.SelectProfile` D-Bus method, so the selection is recorded
even when PPD treats the requested profile as a no-op because it already matches the
held effective profile. When the service is stopped, they fall back to PPD's
`powerprofilesctl set`. `apply` remains an explicit root maintenance escape hatch
that writes the EC/HAC1 profile without changing GNOME; while the daemon runs, its
EC STNM polling treats the resulting firmware change as a manual selection.

Check service health with:

```sh
systemctl status tm2119-power-profile.service
journalctl -u tm2119-power-profile.service
```

## Top-bar power indicator and popup

The `xiaomi-power-osd@mhe10` extension shows a panel button in the top bar whose
symbolic icon reflects the current effective profile (`power-saver`, `balanced`,
or `performance`). It updates automatically from the daemon every 2 seconds and
immediately when the popup opens or a control changes, so Fn+K, GNOME Quick
Settings, CLI, and popup changes are all reflected without reloading the extension.
If the daemon is unreachable the button stays present with a warning icon and the
popup shows the error instead of guessing a profile.

Click the icon to open the compact popup:

- The status header summarizes the effective profile, power source/battery
  percentage, Optimizulina active/fullscreen state, and fullscreen-scaling state.
  Open its submenu to see base profile, active policy source, automatic-policy
  state, low-battery state, PPD holds, scaling error, and any error row.
- **Power Saver**, **Balanced**, and **Performance** pills record a manual profile
  selection through `SelectProfile`. The highlighted pill follows the daemon's
  effective profile after the next status refresh; during an AC game hold or
  low-battery override the effective profile can therefore differ from the base
  profile.
- **Automatic power policy** toggles `automatic_policy`; **Fullscreen fractional
  scaling** toggles `game_disable_fractional_scaling`. Each switch saves only its
  own policy key through the daemon's `SetPolicy` method. While a change is
  pending, the affected control ignores input and polls do not overwrite it; a
  rejected or unauthorized request shows an inline error, reloads the daemon's accepted
  state, and clears the error on the next successful refresh or menu open.
- **Refresh** reloads policy and status; **All settings** opens the full
  preferences window with low-battery and 60 Hz refresh options.

The popup uses the same desktop-user polkit authorization as the preferences window
and CLI; it does not launch `sudo` or `pkexec`. Toggling fullscreen scaling only
changes policy — the daemon performs display writes and preserves HDR/color mode
and RGB range when applying or restoring scale `1`. Top-bar box/position are
configured under **Appearance** in the preferences window and reposition the
indicator without restarting GNOME Shell (see
[`configuration.md`](configuration.md#top-bar-placement-settings)).

## Automatic policy and manual selections

With automatic policy enabled, the daemon applies `ac_profile` while on line power
and `battery_profile` while on battery unless a higher-precedence rule applies.
Manual selections from Fn+K, GNOME Quick Settings, the CLI, or EC-only STNM changes
become the base profile for the current power state:

- With `remember_user_profile = false` (default), a manual selection is temporary:
  it survives a service restart while the power source is unchanged (stored in
  `/run/tm2119-power/state.json`) and clears on the next AC/battery transition or
  reboot.
- With `remember_user_profile = true`, a manual selection is persisted as that
  power state's configured profile.
- Fn+K and CLI selections are recorded even when the selected profile already equals
  the effective held profile; Quick Settings selecting that same already-effective
  held profile is a PPD early-return no-op and cannot change the stored base.
- An EC STNM change observed by polling without a handled hotkey event is treated as
  a manual selection: the daemon sets GNOME/PPD to the matching profile, applies
  hardware, and shows one OSD.
- A game or performance-app override exit always restores the current base profile,
  never a stale saved snapshot.
- When a manual change differs from an active override, the daemon writes the new
  `ActiveProfile` (which releases PPD holds), records the new base, and suppresses
  re-acquiring the override for the current activity set until activity ends; the
  next game/app activation can trigger again.
- Unchanged state does not reapply hardware or re-announce OSD messages.

## PPD holds and external programs

AC-only game/performance-app overrides use PPD's
`HoldProfile("performance", ..., "tm2119-power-profile")`; power-saver wins when
multiple holds exist, and releasing the last hold restores PPD's selected base
profile. Holds owned by another application are respected:

- External hold `ActiveProfile` changes are applied and announced once without
  being recorded as a manual base selection.
- An external `power-saver` hold takes precedence over a game/performance-app
  `performance` hold.
- Base-profile writes are deferred while external holds exist so the daemon does
  not release another program's hold.
- When an external hold releases, PPD may briefly restore a stale selected base; the
  daemon coalesces the signal through one idle reconciliation and applies the pending
  base/activity profile directly, without applying hardware or OSD for the transient
  profile.
- The daemon identifies its own holds by `ApplicationId` because PPD does not expose
  hold cookies in `ActiveProfileHolds`; it tracks its returned cookie for release.

## Low-battery rules

When automatic policy and `low_battery_enabled` are on, on battery, and the battery
percentage is at or below `low_battery_threshold` (default 20%), the daemon overrides
the profile to `power-saver`.

- The override clears only when AC is connected; unplugging later at or below the
  threshold re-arms it.
- **Manual choice wins for the rest of the discharge:** an explicit manual selection
  at or below the threshold is honored until AC has been connected and the laptop is
  later unplugged at or below the threshold.
- **Game behavior is fixed (not configurable):** while an Optimizulina game is active on
  battery at or below the threshold, the running profile is left unchanged and the
  daemon shows one OSD warning through the extension's `ShowWarning(title, body)`
  method. After the game exits, `power-saver` applies if still at or below the
  threshold unless the user made a manual choice during that discharge.
- GNOME Settings Daemon's `power-saver-profile-on-low-battery` automation is disabled
  while installed and restored on uninstall so there are not two competing rules.
- Low-battery warnings and profile transitions are OSD-only; there is no
  desktop-notification fallback. A missing `ShowWarning` method is logged.

## Master automatic-policy toggle

Turning `automatic_policy` off leaves the current effective profile unchanged,
releases the service's automatic holds and inhibitions, stops automatic profile
selection and fullscreen-sensor polling, makes Optimizulina inactive, and restores
managed side effects (refresh, fullscreen scaling, brightness, USB, xray drop-in, and
recorded prior PPD `amdgpu_dpm` state). Fn+K, Quick Settings, CLI `SelectProfile`, and
the OSD continue to work. Re-enabling evaluates and applies policy immediately and
re-enables configured side effects and `amdgpu_dpm`.

## Activity detection and idle inhibition

- **Optimizulina game set:** one unified set is shared by the AC hold, low-battery
  game rule, idle inhibition, fullscreen sensor/scaling, and `dmem-priority`
  protection. It includes native/Flatpak Steam game scopes and markers
  (`SteamAppId`/`SteamGameId` > 0 or `SteamLaunch AppId=`), Steam per-game scopes,
  Lutris, Heroic, Bottles, Gamescope scopes, and app-slice scopes containing a
  Wine/Proton game process. A Flatpak/native Steam client scope is a game only while
  it contains a marked game process. Steam client/`steamwebhelper`, ProtonFixes and
  Proton helpers, `wineserver`, launcher helpers, DSH, and other non-game scopes are
  excluded. Steam app IDs, game scopes, PIDs, and desktop-user UIDs from every game
  scope are tracked for status, holds, inhibition, and scaling.
- **Shared detection settings and reload:** both the power daemon and
  `dmem-priority` read `EXTRA_GAME_GLOBS` and `DETECT_WINE_PROTON` from
  `/etc/dmem-priority.conf` and reload on file changes (`PROTECT_MIB` is dmem-only).
  `DETECT_WINE_PROTON=0` disables Wine/Proton process detection for all reactions;
  launcher globs and Steam markers still apply. See
  [`../architecture/optimizulina.md`](../architecture/optimizulina.md#unified-optimizulina-game-set).
- **AC vs battery:** while a game is active on AC, the daemon holds `performance`
  through PPD. On battery it does not force a profile change and preserves the current
  base/manual profile. Plugging/unplugging during a game adds/removes the AC hold
  accordingly. One 3 s configurable grace tracker covers process handoffs and
  cross-source handoffs and releases the hold after exit.
- **Performance apps:** configured `performance_apps` are matched by exact desktop
  app ID against systemd user app-slice scope names (Flatpak scopes
  `app-flatpak-<id>-*.scope`, GNOME scopes `app-gnome-<desktop-id>-*.scope`, and
  other app scopes). `.desktop` metadata is used only to resolve IDs (including
  `X-Flatpak`); `Exec` basenames are never used, so wrappers work and missing desktop
  files are skipped without failing. A non-empty scope `cgroup.procs` counts as
  running. An empty list disables scanning and matching. On AC this holds
  `performance`; on battery it leaves the base/manual profile unchanged.
- **Idle/screensaver inhibition:** while an Optimizulina game is active, the daemon calls
  logind `Inhibit("idle")` and GNOME SessionManager idle/screensaver actions for the
  active desktop user(s) from the detected game scopes. Inhibition is released on game end, automatic-policy
  disable, and service stop. If neither interface is available, a warning is logged
  and profile switching continues.
- **Limitations:** native games launched outside Steam/launchers and without a
  Wine/Proton process need an `EXTRA_GAME_GLOBS` entry. Activity detection runs only
  while automatic policy is enabled, and performance-app scanning is skipped when its
  list is empty. Configured `performance_apps` remain a separate AC-only override and
  are not treated as Optimizulina games.

## Fullscreen sensor and fractional scaling

The daemon tracks whether a focused fullscreen Optimizulina game is running:

- **Sensor sources:** the OSD extension's `GetFocusedWindowState` method is the
  primary source (focused window fullscreen flag, PID, WM class). The daemon maps the
  PID through `/proc/<pid>/cgroup` to its app-slice scope and requires that scope to
  be in the game set. When the extension/method is unavailable it falls back to
  X11/EWMH inspection (`wmctrl`/`xprop`) under the desktop user's `DISPLAY` and
  `~/.mutter-Xwaylandauth.*`; root's display environment is never used. If neither
  source answers, a diagnostic is logged and scaling is not enabled.
- **Polling:** the sensor is polled at a bounded 0.5–1 s interval, only while an
  Optimizulina game is active and automatic policy is on (regardless of the scaling
  switch), with a short ≤ 1 s timeout and no overlapping calls. It does not run while
  idle, stops when the game ends or automatic policy is disabled, and a hung sensor
  does not block profile switching.
- **Display-layout re-check:** while a focused fullscreen game is active with
  automatic policy and `game_disable_fractional_scaling` enabled, the daemon
  re-checks the display layout at a bounded interval (default 2 s) and re-evaluates
  scaling. If you unplug an external monitor while the game stays fullscreen, scale
  `1` is applied without waiting for an unrelated power, profile, or activity event;
  unchanged state does not re-apply the profile or OSD or rewrite the display
  configuration, and no re-check runs while idle.
- **Automatic state:** `optimizulina.fullscreen` reports a focused fullscreen game on
  any monitor; windowed/unfocused games report `active` without `fullscreen`.
- **`game_disable_fractional_scaling` (default off, AC and battery):** opt-in switch.
  When enabled and a focused fullscreen Optimizulina game runs with the display
  configured as the single built-in logical monitor at a fractional scale, the daemon
  sets that logical monitor to scale `1` non-persistently while preserving mode,
  transform, position, primary status, color mode (for example `bt2100` HDR), RGB
  range, and all other monitors; discovery uses `gdctl show -p` so those properties are
  read and re-emitted on apply. It restores the exact prior scale when
  fullscreen/focus/sensor is lost, the game exits after grace, the switch or automatic
  policy is disabled, or the service stops/uninstalls, keeping the current color mode
  and RGB range; startup reconciles stale saved scaling. Multi-monitor layouts and
  integer scales are left unchanged. On this laptop the switch is currently enabled
  and persisted in `/etc/tm2119-power/policy.conf`, so the next qualifying fullscreen
  launch applies automatically without a mid-game toggle (the default remains off).
- **Manual changes and failures:** if you change the scale manually during a game the
  daemon does not revert it; it latches the manual override for that fullscreen session
  (persisting an overridden record when possible) and leaves the session alone. Manual
  changes are respected whenever a fullscreen game is active with scaling enabled, even
  when scale `1` was not applied yet: if the session started at an integer scale or on
  a multi-monitor layout, the daemon remembers that starting built-in scale and treats
  a later different scale as a manual override (for example, keeping your scale when
  an external monitor is unplugged) instead of applying scale `1`. Leaving fullscreen,
  the game ending, or disabling the switch/policy resets the session so a later
  fullscreen session applies normally. If runtime-state persistence fails, the latch
  stays in memory with a pending error and is retried, so the manual scale is still not
  overwritten. A manual HDR/color-mode or RGB-range change during the session is
  re-read and kept when scaling restores; only scale is compared for the manual
  override latch. A failed `gdctl` command records a pending error and retries without
  blocking profile switching. 60 Hz refresh and scaling coordinate through a shared
  layout writer so both effects are restored together.
- **Native-scaling trial:** the experimental `xwayland-native-scaling` procedure and
  rollback are in [`troubleshooting.md`](troubleshooting.md#fullscreen-scaling-and-native-scaling-trial);
  the toggle remains the supported fallback. Architecture and classification are in
  [`../architecture/optimizulina.md`](../architecture/optimizulina.md).

## Managed side-effect power settings

While automatic policy is enabled, the daemon manages these battery side effects and
restores all of them on AC, automatic-policy disable, service stop (SIGTERM/SIGINT),
and uninstall. Each runs in isolation: a failure is logged and does not block profile
switching. Originals are saved in `/var/lib/tm2119-power/runtime-state.json`.

- **Refresh rate (default off):** runs `gdctl show -p`/`gdctl show --modes` as the
  desktop user to discover the built-in panel and a same-resolution 60 Hz mode (for
  example `2880x1800@60.001` for `2880x1800@90.001`). It is disabled by default
  because GNOME blanks the screen for 2–3 seconds when switching modes on this panel;
  enable `refresh_60hz_battery` to opt in. When enabled, on battery it applies that
  mode with `gdctl set --logical-monitor` preserving scale, transform, position,
  primary status, color mode (including `bt2100` HDR), and RGB range; on
  AC/disable/stop/uninstall it restores the recorded prior mode while keeping the
  current color mode and RGB range. Desktop-not-ready failures are logged and retried;
  missing `gdctl` or no 60 Hz equivalent is skipped without forcing another resolution.
- **Fullscreen fractional scaling (default off):** opt-in
  `game_disable_fractional_scaling`; see
  [Fullscreen sensor and fractional scaling](#fullscreen-sensor-and-fractional-scaling).
  Saved state lives under `fullscreen_scaling` in
  `/var/lib/tm2119-power/runtime-state.json`; `monitors.xml` is never written.
- **Brightness cap (default off):** reads `/sys/class/backlight/*/max_brightness` and
  `brightness`, capping to `brightness_cap_percent` only when enabled and the current
  value exceeds the cap. It restores the prior brightness on AC/disable/stop/uninstall
  only if the current value is still at the cap, so user changes below the cap are not
  clobbered. When disabled it never touches brightness.
- **USB autosuspend (default on):** matches configured `vendor:product` IDs in
  `/sys/bus/usb/devices/*` (default Logitech Nano Receiver `046d:c52f` and SD reader
  `05e3:0749`, including devices behind active hubs) and sets only that device's
  `power/control=auto` on battery. Hubs (class 09 or parent of child devices), the AV
  adapter `343c:0000`, excluded IDs, and unlisted devices are never suspended.
  Original control values are restored on AC/disable/stop/uninstall; exclusions can
  remove a device from the whitelist.
- **Xray timer (default on, 30 s on battery):** when `xray-failover.timer` exists,
  writes `/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf` with
  `OnUnitActiveSec=` cleared and set to `OnUnitActiveSec=30s` (or
  `xray_timer_battery_interval`), runs `systemctl daemon-reload` and
  `systemctl try-restart xray-failover.timer`. On AC/disable/stop/uninstall it
  removes the drop-in and reloads/restarts so the base unit's interval applies again.
  The base timer file is never modified; an absent timer is skipped and logged.
  Persisted drop-ins survive base-package updates and remain effective on battery.
- **PPD `amdgpu_dpm` action (opt-in, default off, master-dependent):** disabled by
  default because PPD's `power-saver` action forces
  `power_dpm_force_performance_level=low`, pinning the GPU to its lowest clocks and
  making the 2880x1800 desktop/browser compositing laggy; enable `amdgpu_dpm_enabled`
  only for measurements or if you accept that trade-off. When enabled through PPD it
  applies while automatic policy and the action toggle are on; the recorded prior
  state in `/var/lib/tm2119-power/conflict-state.json` is restored when either is off
  and reasserted after PPD/package restarts (service startup and PPD name-owner
  changes). On disable/service stop/uninstall, a forced `low` GPU DPM level is reset
  to `auto` because PPD's inactive action does not restore it. `amdgpu_panel_power`
  is never enabled automatically (the connector exposes no `panel_power_savings` on
  this model).
- **Out of scope:** Wi-Fi powersave, background-app/browser management, and modifying
  the OLED brightness setting unless the optional cap is enabled.

## OSD and notifications

Profile changes and low-battery warnings are shown through the native GNOME Shell
OSD provided by `xiaomi-power-osd@mhe10` (`ShowProfile` and `ShowWarning`). The
extension and service use OSD only and emit no desktop notifications; there is no
`notify-send` fallback. If the extension is unavailable, profile switching still
works and the warning is logged. See [`configuration.md`](configuration.md) for the
settings UI and D-Bus/polkit bridge.

## Status output

`tm2119-power-profile status` prints the existing GNOME ActiveProfile, EC STNM,
DPTC, and CPU EPP lines, followed by the running policy snapshot
(`/run/tm2119-power/state.json`). If the service has not written a snapshot, it
reports `Policy state: unavailable (service not running)` and
`Side-effect state: unavailable (service not running)`.

```text
GNOME ActiveProfile: balanced
EC STNM: 0x01
DPTC: 0x00
CPU EPP: balance_performance
Policy state: running
Power source: BATTERY
Battery: 19% (discharging)
Automatic policy: enabled
Base profile: balanced
Effective profile: power-saver
Active policy source: low-battery
Low-battery override: active (threshold 20%, rule enabled)
Low-battery warning: not shown
Low-battery manual choice: none
Low-battery pending after game: no
Game activity: inactive
Optimizulina: inactive
Performance apps: inactive
Idle/screensaver inhibition: inactive (policy enabled)
PPD holds: own=no, external=0
Refresh: active (2880x1800@60.001 from 2880x1800@90.001) (policy enabled)
Brightness cap: inactive (80%, policy disabled)
USB autosuspend: active (8-1.1) (policy enabled)
Xray timer: active (30s) (policy enabled)
Fullscreen scaling: inactive (policy disabled)
amdgpu_dpm: enabled (toggle enabled, prior disabled)
```

The `Optimizulina` line reports `active`/`fullscreen`, game scopes, and available
Steam app IDs; `Fullscreen scaling` reports `applied`, `pending`, `overridden`, or
`inactive` plus the policy state. The snapshot also includes `policy_state` used
across service restarts for temporary manual selections and low-battery exception
state; persistent side-effect originals (including fullscreen scaling) live in
`/var/lib/tm2119-power/runtime-state.json`.
