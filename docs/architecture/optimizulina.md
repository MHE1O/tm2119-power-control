# Optimizulina architecture

Optimizulina is this project's name for its gaming-purpose layer: the unified game
detection, automatic game state, game OSD, `dmem-priority` VRAM protection, and
opt-in fullscreen fractional-scaling control that make gaming comfortable on the
TM2119. It is unrelated to Feral GameMode. There is no separate Optimizulina
service or manual on/off mode: automatic state follows the existing automatic-policy
master toggle and the independently governed `dmem-priority` service.

## Classification

| Area | Belongs to Optimizulina? | Where it lives |
| --- | --- | --- |
| Unified game detection and automatic state | Yes — reactive runtime | `power/optimizulina.py`, `power/tm2119_power/activity.py`, `daemon.py` |
| AC performance hold, low-battery game rule, idle inhibition, game OSD | Yes — driven by the game set | `policy.py`, `daemon.py`, extension |
| Focused-window fullscreen sensor and fullscreen scaling | Yes — opt-in | extension `GetFocusedWindowState`, `fullscreen_sensor.py`, `display_scaling.py` |
| `dmem-priority` VRAM protection | Yes — same game set, independent root service | `dmem-priority/` with its own copy of `power/optimizulina.py` |
| Static gaming assets: fixed RADV provisioning and `tm2119-cu-fix` | Yes — classified here, not a runtime reaction | [`radv-cu-fix.md`](radv-cu-fix.md) |
| General battery side effects (60 Hz refresh, brightness, USB, xray, `amdgpu_dpm`) | No — battery policy, not games | [`overview.md`](overview.md#python-module-map) |
| Feral GameMode and external gaming helpers | No — out of scope | — |
| ACPI/firmware, PPD patch, kernel drivers | No — platform/performance infrastructure | [`firmware-hotkey-ppd.md`](firmware-hotkey-ppd.md) |

## Unified Optimizulina game set

Both the power daemon and `dmem-priority` use one canonical detector,
`power/optimizulina.py` (standard-library Python outside the `tm2119_power`
package). It is installed as a self-contained copy for each service:
`/usr/local/lib/tm2119-power/optimizulina.py` for the power daemon/CLI and
`/usr/local/lib/dmem-priority/optimizulina.py` for `dmem-priority`. The dmem
installer copies its own copy and removes it on uninstall, so root power-control
uninstall cannot break dmem and dmem never imports the power package.

A scope in the user app slice is an Optimizulina game when any of these hold:

1. **Launcher/Steam game scope glob:** the scope name matches the shared launcher
   globs — Steam per-game scopes (`app-steam-app*-*.scope`, `app-steam-[0-9]*-*.scope`),
   Lutris (`app-gnome-lutris-*.scope`, `app-lutris-*.scope`), Heroic
   (`app-gnome-heroic-*.scope`, `app-heroic-*.scope`), Bottles
   (`app-gnome-bottles-*.scope`, `app-bottles-*.scope`), and Gamescope
   (`app-gnome-gamescope-*.scope`, `app-gamescope-*.scope`). Native Steam client
   scopes (`app-gnome-steam-*.scope`) are deliberately **not** globs.
2. **Steam marker/fallback process:** a non-helper process in the scope carries a
   positive `SteamAppId`/`SteamGameId` environment marker or a `SteamLaunch AppId=`
   command-line marker. This is how native Steam client scopes and Flatpak Steam
   scopes (`app-flatpak-com.valvesoftware.Steam-*.scope`) become games while a
   marked game runs; a Flatpak or native Steam client scope without a marked game
   is not a game.
3. **Wine/Proton game process:** an app-slice scope contains a Wine/Proton game
   process (`wine*`, e.g. `wine64-preloader`, or a non-helper `proton*` process) and
   `DETECT_WINE_PROTON` is enabled.

A scope containing only helpers is never a game: Steam client/`steamwebhelper`/
`steam-runtime-launcher-service`/`steam-launch-wrapper`, `reaper`, `pressure-vessel`,
`pv-bwrap`/`bwrap`, `proton`, `protonfixes` (including helper scripts under a
`protonfixes` path), `wineserver`, `wineboot`/`winecfg`/`winetricks`,
`lutris-wrapper`, launcher helpers, DSH scopes, and other non-game scopes are
excluded. This fixes the known ProtonFixes false positive that previously caused a
Steam/DSH scope to be protected by `dmem-priority` or treated as a game. Configured
`performance_apps` remain a separate AC-only override and are not Optimizulina games
unless the unified detector also identifies their running scope as a game.

`activity.py` combines the marker/fallback extraction with the shared detector under
one grace tracker (`SteamActivityTracker`; `UnifiedGameScanner` fills scopes, app IDs,
PIDs, and UIDs). One grace period covers process handoffs and cross-source handoffs
(for example a Steam game replaced by a Lutris/Wine game), so holds, inhibition, and
state do not flicker. Inhibition UIDs come from every detected game scope's
`user-<uid>.slice` path, not only Steam.

### Shared detection settings and reload

Both services read these keys from `/etc/dmem-priority.conf` and reload when the
file mtime/size changes, so they cannot silently diverge. `dmem-priority` scans its
configured desktop-user app slice (`user-1000` / `user@1000.service` on this
single-user laptop), while the power daemon can discover any `user-*/user@*/app.slice`;
the rules are shared, but dmem's protection scope remains the single configured
desktop user's slice.

```ini
EXTRA_GAME_GLOBS="app-gnome-my-game-*.scope app-gnome-another-*.scope"
DETECT_WINE_PROTON=1
```

- `EXTRA_GAME_GLOBS` adds space-separated scope-name globs. Missing, empty, or
  malformed quoting falls back to no extra globs; `PROTECT_MIB` and unknown keys are
  ignored by the detector.
- `DETECT_WINE_PROTON=0` disables Wine/Proton process-based game detection for every
  Optimizulina reaction (power holds, inhibition, dmem protection, and scaling);
  launcher globs and Steam markers still apply. Invalid boolean text falls back to the
  enabled default.
- `PROTECT_MIB` remains dmem-only. `TM2119_OPTIMIZULINA_CONF` is a test-only
  override for the config path; unset it for normal use.

## Automatic state

While automatic policy is enabled, the daemon exposes an `optimizulina` block in
`/run/tm2119-power/state.json`, `GetStatus`, and CLI `status`, retaining the existing
`activity` keys:

```json
"optimizulina": {
  "active": true,
  "fullscreen": true,
  "game_scopes": ["app-gnome-lutris-123.scope"],
  "game_app_ids": ["362890"],
  "performance_apps_active": false,
  "scaling": {"enabled": true, "active": true, "state": "applied", "error": null}
}
```

`active` means the unified game set is non-empty after the grace period and automatic
policy is on; `fullscreen` means the fullscreen sensor reports a focused fullscreen
Optimizulina game on any monitor. Disabling automatic policy makes Optimizulina
inactive, stops sensor polling, and releases holds, inhibition, and fullscreen
scaling. `dmem-priority` is intentionally not gated by this toggle; it remains an
independent always-on service under the Optimizulina umbrella.

## Fullscreen sensor

The installed OSD extension exposes session D-Bus method
`org.tm2119.PowerProfile.GetFocusedWindowState` returning `(fullscreen, pid, wm_class)`
using `global.display.focus_window`, `window.is_fullscreen()`, `get_pid()`, and
`get_wm_class()`, with defensive null handling. It returns `(false, 0, "")` when no
window is focused and reports facts only; it never changes display state.

The daemon calls it through the desktop-user `gdbus` path and maps the reported PID
through `/proc/<pid>/cgroup` to its app-slice scope; the game counts as fullscreen
only when that scope is in the current Optimizulina game set. When the extension or
method is unavailable it falls back to X11/EWMH inspection (`wmctrl -lpGx` and
`xprop -id <win> _NET_WM_STATE _NET_WM_PID` for the active window) under a
desktop-user environment. `DISPLAY` is discovered from processes owned by the
desktop user (preferring `gnome-shell`/`Xwayland`) and `XAUTHORITY` from
`/run/user/<uid>/.mutter-Xwaylandauth.*`; root's `DISPLAY`/`XAUTHORITY` are never
used. If neither source answers, the daemon logs a rate-limited diagnostic and does
not enable scaling.

### Polling budget

- Polls run at a bounded interval (target 0.5–1 s; default 0.75 s) **only while**
  `optimizulina.active` is true and automatic policy is on, regardless of the
  `game_disable_fractional_scaling` switch, so `fullscreen` state is accurate with
  the default-off switch.
- Each sensor call has a short timeout (≤ 1 s), never overlaps a previous in-flight
  call, and is isolated from the main loop in the GLib runtime so a hung helper does
  not block PPD/UPower policy handling. The sensor result is cached; layout reads
  (`gdctl show -p`) happen around transitions and on the bounded layout re-check below,
  not on every sensor poll.
- While a focused fullscreen Optimizulina game is active with automatic policy and
  `game_disable_fractional_scaling` enabled, the daemon also re-checks the current
  display layout at a bounded interval (default 2 s, never on idle paths) and
  re-evaluates scaling. This applies scale `1` after a layout change such as
  unplugging an external monitor without waiting for an unrelated power, profile, or
  activity event; unchanged state performs no profile apply, OSD announcement, or
  display-configuration write.
- No sensor polling happens while idle or after the game ends; idle paths keep their
  existing no-helper behavior.
- If the sensor becomes unavailable while scaling is applied, the daemon fails safe:
  restores the saved prior scale, logs, and continues profile switching.

## Fullscreen fractional scaling

`game_disable_fractional_scaling` (boolean, default `false`, AC and battery) is the
opt-in switch. `FullscreenScalingController` in `power/tm2119_power/display_scaling.py`
applies when the switch and automatic policy are on, the sensor reports a focused
fullscreen Optimizulina game, and the display configuration is a single logical
monitor containing the built-in panel with a fractional scale. Multi-monitor
configurations skip scaling entirely (`fullscreen` may still be true); an integer
scale such as `1` or `2` is left unchanged.

`power/tm2119_power/display_layout.py` is the shared parser/writer for
`gdctl show -p`/`gdctl show --modes`. Discovery reads monitor properties with
`gdctl show -p`; each connector's `color-mode` and `rgb-range` are parsed from its
per-monitor `Properties` block (`color-mode ⇒ bt2100`, `rgb-range ⇒ auto`, tolerating
`=>`/`->`; absent or malformed properties stay `None`). `combine_display_layouts` keeps
those properties from the `show -p` layout while merging modes from
`gdctl show --modes`. Every `gdctl set --logical-monitor` emits all logical monitors
and connectors, including per-monitor `--color-mode`/`--rgb-range` after `--mode`
alongside mode, scale, transform, position, and primary status, never only the
built-in one, and never passes `--persistent`. This preserves HDR (`bt2100`) and RGB
range across fullscreen-scaling apply/restore and 60 Hz refresh apply/restore; writes
always use the freshly read current layout, so a user HDR/color-mode change during a
session is kept on restore and only scale changes are treated as overrides. Field
ownership is split: `RefreshController` owns the built-in mode and
`FullscreenScalingController` owns its scale; each reads the current layout on every
write and changes only its own field, so 60 Hz refresh and scale 1 compose instead of
replaying stale snapshots. Display writes are serialized by the side-effect
coordinator (refresh first, then scaling).

State machine:

1. Save the exact prior scale string (`fullscreen_scaling` in
   `/var/lib/tm2119-power/runtime-state.json`), apply scale `1` preserving mode,
   transform, position, primary status, color mode, and RGB range, then latch
   `applied` so sensor polling does not re-run the write.
2. Compare only the owned scale. If the observed built-in scale differs from 1 while
   applied, treat it as a manual user change: keep an in-memory `overridden` latch for
   the current fullscreen session (persisting the overridden record when possible) and
   do not re-apply or restore while latched. If runtime-state persistence fails, the
   latch and a pending/error status stay in memory and persistence is retried; losing
   fullscreen, ending the game, or toggling the switch off clears the latch. Mode
   changes by refresh are not overrides.
3. Restore the saved prior scale using the current layout (preserving current mode,
   transform, position, primary, color mode, RGB range, and all monitors) on
   fullscreen/focus loss, sensor loss, game exit after grace, switch off,
   automatic-policy off, service stop, uninstall, or stale-state startup
   reconciliation. `monitors.xml` is never written. Startup restores if the current
   built-in scale is still 1; otherwise it clears the stale state so a manual change
   wins. A failed `gdctl` command records a pending error and is retried without
   blocking profile switching.

Manual scale changes are respected while a fullscreen game is active, even when
scaling was not applied: if the session starts at an integer scale such as `2` or on a
multi-monitor layout, the controller records the built-in scale observed at the start
of the fullscreen session. A later reconcile while still fullscreen that observes a
different built-in scale with no active applied record treats that as a manual user
change and latches the same `overridden` session state instead of applying scale `1`
(for example, a manual built-in scale change on a multi-monitor layout remains in
place after an external monitor is unplugged). The baseline is reset when fullscreen
is lost, the game ends, or the switch/policy is disabled so a later fullscreen session
applies normally.

The controller exposes `restore_saved_state()` for uninstall (called by
`migration.py` alongside refresh/brightness/USB/xray). Service stop is handled by
`SideEffectCoordinator.restore_all()` in `side_effects.py`, which reconciles scaling
off along with the other managed side effects. Errors keep the saved state for retry
and make uninstall exit non-zero.

## `dmem-priority` independence

`dmem-priority` keeps its own unit, configuration, installer/uninstaller, and
`PROTECT_MIB` min/low logic. It uses the shared detector copy to protect only the
current Optimizulina game set, clears `dmem.min`/`dmem.low` for scopes that leave the
set, and reconciles stale game protection for its VRAM region at startup; it does
not protect ProtonFixes/Steam/DSH helper scopes. Root `install.sh`/`uninstall.sh` and
`scripts/*` never manage or reference `dmem`; the dmem scripts never touch
power-control files. See [`../operations/dmem-game-vram-priority.md`](../operations/dmem-game-vram-priority.md)
and [`../../dmem-priority/README.md`](../../dmem-priority/README.md).

## Native scaling trial and rollback

GNOME's experimental `xwayland-native-scaling` can remove the compositor overhead
for XWayland titles without changing the display scale. It requires a logout/login
and remains a **user-approved manual trial**, not part of implementation or automated
tests. The fullscreen scaling toggle remains the supported fallback regardless of the
trial outcome.

1. Record the current setting: `gsettings get org.gnome.mutter experimental-features`.
2. Add `xwayland-native-scaling` to the existing list (for example
   `gsettings set org.gnome.mutter experimental-features "['xwayland-native-scaling']"`;
   include any previously listed features, and add `scale-monitor-framebuffer` if the
   desktop requires it for fractional scaling on the trial).
3. Log out and back in, launch a fullscreen game, and compare sharpness and
   performance with the toggle enabled/disabled.
4. Revert by restoring the saved `gsettings get` value, then log out and back in.
   To roll back the fullscreen scaling feature itself, revert the commits, reinstall
   or uninstall, and verify the display scale is no longer 1; non-persistent display
   changes also revert on logout/reboot.

Live `gsettings`/logout steps are never run during documentation, test, or review
work; see [`../user/troubleshooting.md`](../user/troubleshooting.md) for the
operator-facing procedure.

## Boundaries

Out of scope: Feral GameMode, external gaming helpers, battery side effects, RADV
driver/CU behavior, ACPI/firmware, and changing the live system during implementation
or verification. Live deployment, `dmem` redeployment, and the native-scaling trial
are separate user-approved actions.
