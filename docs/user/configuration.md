# Configuration and settings UI

Policy configuration lives in root-owned `/etc/tm2119-power/policy.conf` and is
written atomically by the daemon. `TM2119_POLICY_CONFIG` overrides the path for
tests. The file uses `key = value` lines; lists are comma-separated. Missing files
use defaults; malformed files are reported and the daemon starts with defaults
rather than overwriting the file.

## Policy keys and defaults

| Key | Default | Range / values |
| --- | --- | --- |
| `automatic_policy` | `true` | boolean — master automatic-policy toggle |
| `ac_profile` | `balanced` | `power-saver`, `balanced`, `performance` |
| `battery_profile` | `power-saver` | `power-saver`, `balanced`, `performance` |
| `remember_user_profile` | `false` | boolean |
| `performance_apps` | empty | comma-separated desktop application IDs |
| `low_battery_enabled` | `true` | boolean |
| `low_battery_threshold` | `20` | 0–100 percent |
| `refresh_60hz_battery` | `false` | boolean — opt-in; GNOME blanks the screen briefly during mode switch |
| `game_disable_fractional_scaling` | `false` | boolean — opt-in; sets the single built-in display to scale 1 during focused fullscreen Optimizulina games (AC and battery; brief display reconfiguration; skipped with external monitors; preserves HDR/color mode and RGB range) |
| `brightness_cap_enabled` | `false` | boolean |
| `brightness_cap_percent` | `80` | 1–100 percent |
| `usb_autosuspend_enabled` | `true` | boolean |
| `usb_autosuspend_devices` | `046d:c52f, 05e3:0749` | comma-separated `vendor:product` IDs |
| `usb_autosuspend_exclusions` | empty | comma-separated `vendor:product` IDs |
| `xray_timer_enabled` | `true` | boolean |
| `xray_timer_battery_interval` | `30` | 1–3600 seconds |
| `idle_inhibition_enabled` | `true` | boolean |
| `amdgpu_dpm_enabled` | `false` | boolean — opt-in; forces GPU clocks low in power-saver (can cause desktop/browser lag) |
| `activity_grace_seconds` | `3` | 0–60 seconds |
| `ec_poll_interval_seconds` | `2` | 1–60 seconds |

Values are validated by the daemon. Boolean keys accept `true`/`false` (and
`yes`/`no`, `1`/`0`, `on`/`off` in the file); profiles must be one of the three
listed names; integer keys must be within their ranges; list entries are
normalized (trimmed, deduplicated, USB IDs lowercased). Desktop app IDs must not
contain `/`; USB IDs use `vvvv:pppp` hex form. Invalid values are rejected and
leave active policy/config unchanged.

`game_disable_fractional_scaling` is off by default. When enabled it applies on both
AC and battery only while a focused fullscreen Optimizulina game runs on the single
built-in logical monitor, sets scale 1 without persisting it, and restores the exact
prior scale on focus/fullscreen/sensor loss, game exit, switch off, automatic-policy
off, stop, or uninstall. Manual scale changes win and multi-monitor layouts are left
unchanged. See [`usage.md`](usage.md#fullscreen-sensor-and-fractional-scaling) and
[`../architecture/optimizulina.md`](../architecture/optimizulina.md#fullscreen-fractional-scaling).
The optional user-approved `xwayland-native-scaling` trial and rollback procedure is
in [`troubleshooting.md`](troubleshooting.md#fullscreen-scaling-and-native-scaling-trial);
the fullscreen scaling toggle remains the fallback.

## Extension settings UI and notifications

`xiaomi-power-osd@mhe10` keeps its existing `ShowProfile` OSD behavior and adds:

- `prefs.js` (GNOME Shell extension preferences) exposing all policy settings:
  master automatic-policy toggle, AC/battery default profiles,
  `remember_user_profile`, performance-apps list, low-battery enable/threshold,
  refresh 60 Hz, `game_disable_fractional_scaling`, brightness cap enable/percent, USB
  autosuspend enable/whitelist/exclusions, xray timer enable/interval, idle
  inhibition, `amdgpu_dpm` toggle, activity grace, and EC poll interval, plus live
  status and manual profile selection. Fixed Optimizulina game AC behavior, fixed
  manual-wins-until-AC behavior, and fixed warn-then-apply low-battery game behavior
  are shown as read-only descriptions and are not configurable.
- Changes are validated by the daemon, persisted atomically to
  `/etc/tm2119-power/policy.conf`, and applied live without restarting the service.
  Invalid values are rejected with an error reported by the UI and leave active
  policy/config unchanged.
- A system D-Bus API `org.tm2119.PowerPolicy` at `/org/tm2119/PowerPolicy` with
  methods `GetPolicy`, `SetPolicy`, `GetStatus`, and `SelectProfile`. Modifying
  methods authorize the installer's desktop user via the
  `org.tm2119.power-policy.modify` polkit action and desktop-user-scoped rule
  (`/etc/polkit-1/rules.d/50-tm2119-power-policy.rules`); root is also authorized.
  Other local users are rejected without changing policy.
- `ShowWarning(title, body)` uses the same native GNOME Shell OSD path with a
  warning icon for low-battery warnings. The extension and service use OSD only
  and emit no desktop notifications; there is no `notify-send` fallback.
- `GetFocusedWindowState` returns `(fullscreen, pid, wm_class)` for the focused
  Shell window (or `(false, 0, "")` when none is focused) for the daemon's fullscreen
  sensor. It reports facts only and never changes display state.

## Top-bar power indicator and popup

The extension adds a panel button whose icon follows the current effective power
profile: `power-saver` uses `power-profile-power-saver-symbolic`, `balanced` uses
`power-profile-balanced-symbolic`, and `performance` uses
`power-profile-performance-symbolic`. An unknown or null profile falls back to the
neutral balanced icon with an unavailable accessible name; an unreadable daemon
status uses `dialog-warning-symbolic` instead of crashing the Shell. The indicator
updates from a 2-second asynchronous `GetStatus` poll and refreshes immediately on
menu open, after a mutation, and when Refresh is pressed.

Clicking the indicator opens a compact popup:

- The status header shows the effective profile, power source and battery
  percentage, Optimizulina active/fullscreen state, and fullscreen-scaling state.
  Its submenu shows detailed status including base profile, active policy source,
  automatic-policy state, low-battery state, PPD holds, scaling error, and any
  inline error message.
- **Power Saver**, **Balanced**, and **Performance** pills call `SelectProfile`.
  The highlighted pill always reflects the daemon's effective profile after the
  next status read, including AC game holds or low-battery overrides; no pill is
  highlighted when the profile is unknown.
- **Automatic power policy** and **Fullscreen fractional scaling** switches send
  partial `SetPolicy` updates containing only `automatic_policy` or
  `game_disable_fractional_scaling`. While a mutation is pending, affected
  controls ignore input and polls cannot overwrite their pending state. On a
  rejected update or authorization error the popup shows the error inline, logs a
  warning, and reloads the daemon's accepted state; the error clears on the next
  successful refresh or menu open.
- **Refresh** reloads policy and status; **All settings** opens the existing
  preferences window (where low-battery and 60 Hz refresh options remain).

All reads and mutations use the system D-Bus `org.tm2119.PowerPolicy` API
(`GetPolicy`, `GetStatus`, `SetPolicy`, `SelectProfile`) through the existing
desktop-user-scoped `org.tm2119.power-policy.modify` polkit rule. The popup does
not add a privileged helper or require an extra `sudo`/`pkexec` prompt. The
extension performs no display writes: changing the fullscreen-scaling switch only
persists `game_disable_fractional_scaling`, and the daemon preserves HDR/color mode
(`bt2100`) and RGB range when applying or restoring scale `1`, per the
Optimizulina display-write contract. The extension uses OSD-only feedback and never
calls desktop notifications.

## Top-bar placement settings

Top-bar placement is stored in the extension-local GSettings schema
`org.gnome.shell.extensions.xiaomi-power-osd` at path
`/org/gnome/shell/extensions/xiaomi-power-osd/`, editable under **Appearance** in
the preferences window:

| Key | Default | Values |
| --- | --- | --- |
| `panel-box` | `right` | enum: `left`, `center`, `right` |
| `panel-position` | `0` | integer 0–50 (index inside the selected box) |

Changing either key repositions the indicator without restarting GNOME Shell:
the menu closes, the old button is destroyed after a short close delay, and a new
button is added at the selected box/index. Unknown box values fall back to `right`
and out-of-range positions are clamped to a valid non-negative index. Placement
values persist in the desktop user's dconf across reinstall, disable/enable, and
session restart; reinstalling the extension does not reset them.

The extension advertises its UI capability through
`org.tm2119.PowerProfile.GetUiVersion` returning `"2"` (the installer also probes
`GetFocusedWindowState`). GNOME Shell caches extension modules and schema metadata
in the running process, so after an update the installer warns to log out and back
in if the running Shell still reports an old/missing `GetUiVersion` or
`GetFocusedWindowState`; see [`troubleshooting.md`](troubleshooting.md).

For the behavior controlled by these settings, see [`usage.md`](usage.md). For
the OSD/extension implementation, see
[`../architecture/overview.md`](../architecture/overview.md); for the game
classification, shared dmem settings, and native-scaling trial, see
[`../architecture/optimizulina.md`](../architecture/optimizulina.md).
