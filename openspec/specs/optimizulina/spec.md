# optimizulina Specification

## Purpose

Defines Optimizulina, the project's gaming-purpose layer: one unified game set and automatic state, the focused-window fullscreen sensor, dmem VRAM protection over that set, and opt-in fullscreen fractional-scaling control.

## Requirements

### Requirement: Unified Optimizulina game set

The daemon SHALL derive one Optimizulina game set from native/Flatpak Steam markers or fallback processes, configured Steam-launcher, Lutris, Heroic, Bottles, and Gamescope scopes, and app-slice Wine or Proton game processes. Scopes containing only Steam client/helpers, Proton/ProtonFixes helpers, launcher helpers, DSH, or other non-game processes SHALL NOT be games. The set and its scopes SHALL drive AC hold, low-battery rule, inhibition, dmem protection, and fullscreen scaling.

#### Scenario: Steam game is in the game set

- **WHEN** a native or Flatpak Steam game scope is active
- **THEN** the Optimizulina game set includes that scope and exposes its Steam app ID where available

#### Scenario: Flatpak Steam game in its Steam scope is in the game set

- **WHEN** the Flatpak Steam scope contains a marked Steam game process
- **THEN** the Optimizulina game set includes that scope and its Steam app ID while the Flatpak Steam client alone is not a game

#### Scenario: Launcher scope is in the game set

- **WHEN** an active Steam-launcher, Lutris, Heroic, Bottles, or Gamescope game scope is present in the app slice
- **THEN** the Optimizulina game set includes that scope

#### Scenario: Wine or Proton game outside a launcher scope is in the game set

- **WHEN** an app-slice scope contains a Wine or Proton game process
- **THEN** the Optimizulina game set includes that scope

#### Scenario: Non-game helpers are not in the game set

- **WHEN** only the Steam client, steamwebhelper, Proton or ProtonFixes helper, launcher helper, DSH subprocess, or another non-game scope is active
- **THEN** the Optimizulina game set is empty and no game hold, inhibition, dmem protection, or scaling is triggered for those scopes

#### Scenario: Brief handoff keeps the game set active

- **WHEN** one game process exits and a replacement game process appears within the existing grace period
- **THEN** the Optimizulina game set remains active without flickering state or reactions

### Requirement: Performance apps remain a separate override

Configured `performance_apps` SHALL remain the existing AC-only performance override. They SHALL NOT be treated as Optimizulina games for the low-battery game rule, idle inhibition, dmem VRAM protection, or fullscreen scaling unless unified game detection also identifies their running scope as a game.

#### Scenario: Performance app alone is not an Optimizulina game

- **WHEN** a configured performance app runs on AC and its scope is not detected as a game
- **THEN** the AC performance hold applies while the Optimizulina game set stays empty, with no low-battery game rule, inhibition, dmem protection, or scaling

### Requirement: Optimizulina automatic state

The daemon SHALL expose automatic Optimizulina state without a separate service or manual toggle: `active` while at least one Optimizulina game is active after the grace period, and `fullscreen` while the fullscreen sensor reports a focused fullscreen game on any monitor. Runtime state and CLI `status` SHALL report the state, game scopes, and Steam app IDs where available. Disabling automatic policy SHALL make Optimizulina inactive and release its automatic game reactions.

#### Scenario: Game activity sets the active state

- **WHEN** an Optimizulina game is active in a window or without focus
- **THEN** Optimizulina reports `active` and not `fullscreen`

#### Scenario: Focused fullscreen game sets fullscreen

- **WHEN** an Optimizulina game has a focused fullscreen window
- **THEN** Optimizulina reports both `active` and `fullscreen`

#### Scenario: Alt-tab clears fullscreen only

- **WHEN** the user alt-tabs or minimizes the game while it keeps running
- **THEN** Optimizulina reports `fullscreen` false and keeps `active` true

#### Scenario: No game means inactive

- **WHEN** no Optimizulina game is running after the grace period
- **THEN** Optimizulina reports neither `active` nor `fullscreen`

#### Scenario: Automatic policy disabled releases Optimizulina

- **WHEN** automatic policy is disabled while Optimizulina is active or fullscreen
- **THEN** Optimizulina becomes inactive and holds, inhibitions, and fullscreen scaling are released

#### Scenario: Status reports Optimizulina state

- **WHEN** the user runs `tm2119-power-profile status` while a game is active
- **THEN** the output includes Optimizulina active/fullscreen state, game scopes, and available Steam app IDs

### Requirement: Fullscreen sensor for Optimizulina games

The installed OSD extension SHALL expose a session D-Bus method reporting whether the focused window is fullscreen, its process ID, and its WM class. The daemon SHALL use this sensor as its primary fullscreen/focus source, map the process ID to an Optimizulina game scope, and fall back to X11/EWMH inspection when the extension or method is unavailable. If neither source is available, it SHALL not enable scaling and SHALL log a diagnostic.

#### Scenario: Extension reports a focused fullscreen game

- **WHEN** the extension reports a focused fullscreen window whose process belongs to an Optimizulina game scope
- **THEN** the daemon treats the game as fullscreen and focused

#### Scenario: Extension reports a windowed or unrelated fullscreen window

- **WHEN** the extension reports a windowed game, a non-game window, or a fullscreen window not in the game set
- **THEN** the daemon does not treat it as a fullscreen Optimizulina game

#### Scenario: Extension unavailable uses X11 fallback

- **WHEN** the extension or its method is unavailable and an X11/XWayland Optimizulina game window is focused and fullscreen
- **THEN** the daemon detects the fullscreen game through X11/EWMH inspection

#### Scenario: No sensor does not enable scaling

- **WHEN** neither the extension nor X11/EWMH inspection is available and scaling is not applied
- **THEN** the daemon makes no scaling change, logs a diagnostic, and continues profile switching

### Requirement: Fullscreen fractional-scaling activation

`game_disable_fractional_scaling` SHALL default to false. When the switch and automatic policy are enabled, the sensor reports a focused fullscreen Optimizulina game, and the display configuration is a single logical monitor containing the built-in panel, the daemon SHALL set that logical-monitor scale to 1 using a non-persistent display configuration, preserving mode, transform, position, and primary status. It SHALL apply on AC and battery only when the current scale is fractional.

#### Scenario: Switch disabled leaves scaling unchanged

- **WHEN** `game_disable_fractional_scaling` is false and a fullscreen Optimizulina game runs
- **THEN** the daemon makes no display-scale change

#### Scenario: Fullscreen game on AC enables scale 1

- **WHEN** the switch is enabled, the laptop is on AC, the current built-in scale is fractional, and a focused fullscreen game is reported
- **THEN** the daemon sets that logical monitor to scale 1 without persisting it and preserves its mode, transform, position, and primary status

#### Scenario: Fullscreen game on battery enables scale 1

- **WHEN** the same conditions hold on battery power
- **THEN** the daemon applies the same scale-1 configuration

#### Scenario: Windowed or unfocused game leaves scaling unchanged

- **WHEN** an Optimizulina game is running windowed or is not focused
- **THEN** the daemon leaves the display scale unchanged

#### Scenario: Integer scale is left unchanged

- **WHEN** the current built-in scale is already an integer value such as 1 or 2
- **THEN** the daemon performs no display-scale change

#### Scenario: Enabling the switch or policy mid-game applies scaling

- **WHEN** a focused fullscreen Optimizulina game is already running and the switch or automatic policy becomes enabled
- **THEN** the daemon applies the scale-1 configuration if the other activation conditions hold

#### Scenario: Startup with a fullscreen game applies scaling

- **WHEN** the daemon starts while a focused fullscreen Optimizulina game is already running and activation conditions hold
- **THEN** the daemon applies the scale-1 configuration

#### Scenario: Multi-monitor configuration leaves scaling unchanged

- **WHEN** the display configuration has more than one logical monitor, or the focused fullscreen game is on an external monitor
- **THEN** Optimizulina may report the game as fullscreen but the daemon makes no scaling change to the built-in panel or other monitors

#### Scenario: Display layout change during fullscreen is re-evaluated

- **WHEN** a focused fullscreen Optimizulina game starts with an external monitor attached (so scaling is skipped) and the display configuration later becomes the single built-in logical monitor while the game remains fullscreen and focused
- **THEN** the daemon re-evaluates at a bounded interval and applies scale 1 without waiting for an unrelated power, profile, or activity event

### Requirement: Fullscreen scaling restoration and safety

The daemon SHALL restore the exact saved fractional scale and layout when the game loses fullscreen or focus, the fullscreen sensor becomes unavailable, the game exits, or when the switch, automatic policy, or service stops or uninstalls, and SHALL reconcile stale saved state at startup. It SHALL not overwrite a scale the user changed manually during a game, SHALL coordinate with the 60 Hz refresh side effect, and SHALL record apply failures as pending without blocking profile switching.

#### Scenario: Focus or fullscreen loss restores the prior scale

- **WHEN** a fullscreen game alt-tabs, minimizes, or leaves fullscreen while the scaling toggle remains enabled
- **THEN** the daemon restores the saved fractional scale and layout

#### Scenario: Sensor loss restores the prior scale

- **WHEN** an applied fullscreen game's fullscreen sensor becomes unavailable
- **THEN** the daemon restores the saved fractional scale and layout and logs a diagnostic

#### Scenario: Game exit restores the prior scale

- **WHEN** the last game process exits and the grace period expires
- **THEN** the daemon restores the saved fractional scale and layout

#### Scenario: Disabling the switch or automatic policy restores the prior scale

- **WHEN** the user disables `game_disable_fractional_scaling` or automatic policy while scale 1 is applied
- **THEN** the daemon restores the saved fractional scale and layout

#### Scenario: Stop and uninstall restore saved scaling state

- **WHEN** the service stops or is uninstalled while scale 1 is applied
- **THEN** the saved fractional scale and layout are restored from runtime state

#### Scenario: Startup reconciles stale scaling state

- **WHEN** the daemon starts with saved scaling state and no fullscreen game is active
- **THEN** it restores the saved prior scale if the current scale is still 1, and otherwise clears the stale state

#### Scenario: Manual scale change is not overwritten

- **WHEN** the user changes the display scale manually while a fullscreen game is active
- **THEN** the daemon does not revert the user's change and clears its saved scaling state

#### Scenario: 60 Hz refresh coordination preserves both effects

- **WHEN** the 60 Hz refresh side effect is active and fullscreen scaling is applied or restored
- **THEN** the display keeps or restores the 60 Hz mode while the fractional scale is preserved or restored

#### Scenario: Scaling failure stays pending without blocking policy

- **WHEN** a `gdctl` scaling command fails
- **THEN** the daemon logs the failure, records a pending error, keeps profile switching working, and retries restoration or apply

### Requirement: dmem VRAM protection uses the Optimizulina game set

`dmem-priority` SHALL apply its configured `PROTECT_MIB` min/low protection only to scopes in the Optimizulina game set, using the same game-scope detection and detection settings as the power daemon. It SHALL clear protection from scopes that leave the set and reconcile stale protections at startup. The service SHALL remain governed by its own unit and configuration, independent of automatic policy.

#### Scenario: Detected game scope receives dmem protection

- **WHEN** `dmem-priority` runs while a Lutris, Heroic, Bottles, Gamescope, Steam, or Wine/Proton game scope is in the Optimizulina game set
- **THEN** the service applies the configured `PROTECT_MIB` value to that scope's dmem min/low protection

#### Scenario: Scope that leaves the game set loses protection

- **WHEN** a tracked game scope exits or is no longer in the Optimizulina game set
- **THEN** `dmem-priority` resets its dmem min/low protection

#### Scenario: Stale protection from a previous run is reconciled at startup

- **WHEN** `dmem-priority` starts and finds stale game protection in an app-slice scope that is not in the current game set
- **THEN** it clears that stale protection and logs the reconciliation

#### Scenario: dmem and the power daemon use the same game set

- **WHEN** the unified game set changes, including launcher and Wine/Proton scopes
- **THEN** the scopes dmem protects match the scopes reported by Optimizulina game detection

### Requirement: dmem never protects non-game scopes

`dmem-priority` SHALL NOT apply game protection to scopes containing only Steam client/helpers, Proton or ProtonFixes helpers, DSH, launcher helpers, or other non-game processes. Game protection applies only to scopes in the Optimizulina game set.

#### Scenario: ProtonFixes or Steam/DSH scope is not protected

- **WHEN** a ProtonFixes helper, Steam client/helper, or DSH scope is active without a game
- **THEN** `dmem-priority` does not apply game protection to it and clears protection it previously applied

### Requirement: Display configuration writes preserve color mode and RGB range

The daemon SHALL preserve every monitor's color mode (including `bt2100` HDR) and RGB range whenever a complete `gdctl set` configuration is emitted for fullscreen fractional-scaling changes or 60 Hz refresh changes, re-emitting those properties alongside mode, scale, transform, position, and primary status. Restoring scale or refresh mode SHALL retain the current color mode and RGB range.

#### Scenario: HDR color mode is preserved when scaling applies

- **WHEN** the built-in monitor is in `bt2100` color mode with RGB range `auto`, a fullscreen Optimizulina game is active, and the daemon applies scale `1`
- **THEN** the emitted configuration includes `bt2100` color mode and `auto` RGB range, and `gdctl` still reports `color-mode bt2100`

#### Scenario: HDR color mode is preserved when scaling restores

- **WHEN** scale `1` was applied while the built-in monitor was in `bt2100` color mode and the daemon restores the saved fractional scale
- **THEN** the restored configuration keeps `bt2100` color mode and the RGB range while restoring the prior scale

#### Scenario: HDR color mode is preserved across 60 Hz refresh apply and restore

- **WHEN** the 60 Hz refresh side effect switches the built-in monitor to a 60 Hz mode on battery and later restores its prior mode while HDR is enabled
- **THEN** both emitted configurations keep `bt2100` color mode and the RGB range
