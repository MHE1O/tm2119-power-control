# Proposal

## Why

Optimizulina is the project's name for its own gaming-purpose layer (unrelated to Feral GameMode): the pieces and optimizations that make gaming comfortable. Today that layer is split across two independent game detectors with no common state. `tm2119-power-profile` detects only Steam games plus configured performance apps, while the separate `dmem-priority` service scans its own launcher/Wine/Proton rules and has already protected a Steam/DSH scope because a ProtonFixes helper matched its `proton*` scan. There is also no way to avoid the compositor overhead of fractional scaling (1.6667 logical scale makes XWayland render at 3456x2160 before downscaling to the 2880x1800 panel) while a fullscreen game runs.

## What Changes

- Define Optimizulina as the named umbrella and automatic mode for the project's gaming-purpose set: unified game detection and state drive the AC performance hold, low-battery game rule, idle inhibition, dmem VRAM priority, game OSD, and the new fullscreen scaling control. Static gaming assets (RADV CU fix/provisioning) are classified under Optimizulina; general battery side effects (60 Hz refresh, brightness, USB, xray, `amdgpu_dpm`), Feral GameMode, and external tools stay outside it.
- Unify tm2119 and dmem game detection into one Optimizulina game set: native/Flatpak Steam game scopes; Steam-launcher, Lutris, Heroic, Bottles, and Gamescope scopes; and app-slice scopes containing a Wine/Proton game process. Steam client/helpers, Proton/ProtonFixes, launcher helpers, DSH, and other non-game scopes are excluded. Configured `performance_apps` remains a separate AC-only override and is not treated as a game.
- Expose automatic Optimizulina state (`active`, `fullscreen`, game scopes and Steam app IDs) in daemon runtime state and CLI `status`; no separate service and no manual on/off mode. It follows the existing automatic-policy master toggle.
- Make `dmem-priority` use the same canonical game detection (via its own installed copy of the shared detector) and protect only the unified Optimizulina game set, clearing protection from scopes that leave the set and reconciling stale protections at startup; fixes ProtonFixes/Steam/DSH false positives while keeping `PROTECT_MIB` min/low behavior and its independent service and root-uninstall boundary.
- Add an opt-in `game_disable_fractional_scaling` setting (default off, AC and battery): while a focused fullscreen Optimizulina game runs with the display configuration as the single built-in logical monitor, set that logical-monitor scale to 1 non-persistently while preserving mode, transform, position, and primary status; restore the exact prior scale when fullscreen/focus/sensor is lost, the game exits, the switch or automatic policy is disabled, or the service stops/uninstalls; respect manual scale changes and coordinate with 60 Hz refresh through a shared all-monitors display helper.
- Add a focused-window fullscreen sensor to the installed OSD extension as the primary source (with X11/EWMH fallback), reporting fullscreen state, PID, and WM class.
- Document the Optimizulina classification and behavior (architecture, configuration, usage, troubleshooting, maintenance), and trial GNOME's experimental `xwayland-native-scaling` while keeping the toggle as fallback.
- **Out of scope:** Feral GameMode, external gaming helpers, battery side effects, RADV driver/CU behavior, ACPI/firmware, and changing the live system during implementation or verification (live deploy and the logout-required native-scaling trial are separate user-approved steps).

## Capabilities

### New Capabilities
- `optimizulina`: unified gaming-purpose game set, automatic mode state, fullscreen sensor, dmem game protection, and fullscreen-focused fractional-scaling control.

### Modified Capabilities
- `activity-power-policy`: game activity hold, low-battery game rule, idle inhibition, focus-polling exception, exposed settings, status output, and display refresh side effects use the Optimizulina game set/state, expose the new scaling switch, and preserve all logical monitors in `gdctl set`.
- `power-policy-installation`: extension bridge includes the fullscreen sensor method, and uninstall/restore handles saved fullscreen-scaling state.

## Impact

- **Runtime code:** `power/tm2119_power/{activity,daemon,daemon_runtime,side_effects,config,status,desktop,system,...}.py`, new Optimizulina detection and display-scaling modules; `gnome-extension/xiaomi-power-osd@mhe10/{extension.js,prefs.js}`.
- **Components/scripts:** `dmem-priority/` daemon/detection integration (built on the `organize-project-structure` baseline); no live root service change.
- **Docs/tests:** `docs/architecture/optimizulina.md`, user configuration/usage/troubleshooting, maintenance repo map/testing/change checklists, README/docs index; unit tests, fake-`gdctl` tests, headless GNOME Shell checks, docs/link tests.
- **Specs:** new `optimizulina`; updated `activity-power-policy` and `power-policy-installation`. RADV and other static gaming assets are classified under Optimizulina in docs only.
