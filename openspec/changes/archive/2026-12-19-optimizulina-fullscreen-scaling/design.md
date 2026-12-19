# Design

## Context

See `proposal.md` for motivation. Implementation lands on top of `organize-project-structure` (docs layout, `dmem-priority/` component, archived behavior truth, doc/link tests). That change is a prerequisite; this branch is based on its merged result.

Current facts that shape the approach:

- `power/tm2119_power/activity.py` has `SteamScanner`/`SteamActivityTracker` (native/Flatpak Steam markers and fallback, grace) and `PerfAppDetector`. It is Steam plus performance-apps only and has no launcher/Wine rules.
- `dmem-priority` (live `/usr/local/sbin/dmem-priority`, config `/etc/dmem-priority.conf`) independently matches game scope globs and scans `app.slice` for `wine*`/`proton*`/`gamescope*`; its ProtonFixes match in a Steam/DSH scope caused the known false positive. It is an optional separate root service and must stay independent of root power-control install/uninstall.
- `daemon.py`/`daemon_runtime.py` run the reconcile/state loop; `side_effects.py` has the `gdctl` refresh controller; `desktop.py` has `run_as_desktop`; extension D-Bus methods are in `extension.js`. The live extension is separate from the repo copy until a user-approved install.
- GNOME Shell 50.6 uses `global.display.focus_window` and `window.is_fullscreen()`; `get_pid()` and `get_wm_class()` are available. X11 EWMH `_NET_WM_STATE_FULLSCREEN` is supported and `wmctrl`/`xprop` work on XWayland windows.
- Current built-in panel: logical monitor scale 1.6666666269302368 over 2880x1800@90.001; `gdctl set` without `--persistent` is transient and leaves `monitors.xml` untouched. `gdctl set --verify` accepted scale 1 and the exact restore scale; `gdctl set` builds a complete config from only the supplied logical-monitor arguments, so omitting other monitors disables them.
- `RefreshController` currently replays a stored full layout on restore; that stored scale can clobber a scale change made by the new controller. The shared display helper below fixes that ownership split and emits all monitors.

## Goals / Non-Goals

**Goals:**

- One canonical Optimizulina game-set definition shared by tm2119 and dmem, covering Steam markers/fallback, launcher scopes, and Wine/Proton games while excluding helper-only scopes.
- Automatic observable `active`/`fullscreen` state; no new daemon or manual mode.
- Safe opt-in fullscreen fractional-scaling toggle with exact restore, manual-change respect, non-persistent display changes, and safe coexistence with 60 Hz refresh.
- Extension fullscreen/focus sensor primary; X11 fallback; bounded short-timeout polling only while a game is active.
- Tests and docs delivered with their work; no live-system deployment or logout in implementation.

**Non-Goals:**

- Folding dmem into `tm2119-power-profile`, removing its independent unit, or adding UI for dmem detection tuning.
- Scaling multi-monitor layouts. Scaling applies only when the display configuration is the single built-in logical monitor; with an external monitor attached it is left unchanged (fullscreen state still reports true).
- Changing performance-app semantics, battery side effects, RADV behavior, Feral GameMode, or external helpers.
- Executing the `xwayland-native-scaling` logout/login trial in implementation; deliver its procedure and the fallback toggle.

## Decisions

### D1. One canonical Optimizulina detector, self-contained installed services

The canonical source is `power/optimizulina.py` (pure standard-library Python, not inside the installable package directory): shared helper/ignore lists, launcher globs, Wine/Proton game detection with exclusions, PID-to-scope/UID helpers, Steam marker/fallback classification compatibility, and a settings loader for `/etc/dmem-priority.conf`.

- `activity.py` imports it and combines it with the existing `SteamScanner` marker/fallback extraction (Steam app IDs, Flatpak native games) and the existing grace logic; it keeps `PerfAppDetector` separate.
- Game-set membership: (a) a scope matching a launcher/game glob (Steam per-game, Lutris, Heroic, Bottles, Gamescope); (b) an app-slice scope containing a Wine or Proton game process, not merely a ProtonFixes/helper process; (c) a scope containing a Steam marker/fallback game process, including a Flatpak/native Steam scope when a marked game is running; (d) any scope containing such a game process/UID. A scope containing only Steam client/helpers, ProtonFixes/Proton/wineserver helper, launcher helper, DSH, or another non-game process is never a game. Flatpak Steam client alone is not a game, but its scope is a game while it contains a marked game process.
- Use one grace tracker for the unified set (including cross-source handoff such as Steam game → Lutris/Wine replacement); inhibition UIDs come from the detected game scopes/processes rather than only Steam.
- `dmem-priority` imports the detector from a **self-contained installed copy**: its optional installer copies `power/optimizulina.py` to `/usr/local/lib/dmem-priority/optimizulina.py` (and its uninstall removes that file); the daemon loads that file explicitly by path via `importlib` (no `sys.path` or power-package import). Root `install.sh` installs its own copy to `/usr/local/lib/tm2119-power/optimizulina.py`. Root uninstall therefore cannot break dmem, and dmem needs no runtime dependency on the power package. Tests run against the repo source via an explicit path. The dmem component README/install/tests state this layout and keep ownership separated from root install/uninstall.
- Detection settings: both copies read `EXTRA_GAME_GLOBS` and `DETECT_WINE_PROTON` from `/etc/dmem-priority.conf` (defaults: built-in globs, Wine/Proton on); both reload when the file mtime/config changes so they cannot silently diverge. `PROTECT_MIB` remains dmem-only. Document that these dmem settings now control Optimizulina game detection for all reactions (including `DETECT_WINE_PROTON=0` disabling Wine/Proton game reactions), and cover invalid values consistently in tests.
- `dmem-priority` keeps its own `PROTECT_MIB` min/low writes and service loop, and on every reconcile clears non-zero min/low for its VRAM region on any app-slice scope in the configured desktop-user slice that is not in the current game set (including stale protections from prior runs), logging each clear; this enforces "only Optimizulina game scopes are protected" rather than trying to track ownership across restarts. Tests use fake cgroup tables for apply, clear-on-exit, replacement, and stale-startup cases. dmem's app-slice discovery remains the configured desktop-user slice (user-1000 here), while the power daemon discovers all `user-*/user@*/app.slice`; rules are shared, and multi-user dmem protection is a documented limitation.

Alternatives considered: duplicated rules in dmem (rejected: drift and the exact false-positive bug); dmem importing the power package from `/usr/local/lib/tm2119-power` (rejected: root uninstall breaks dmem); dmem consuming a tm2119-published scope file (rejected: dmem stops protecting when automatic policy is off or the power daemon is down); folding dmem into tm2119 (rejected: larger root-service migration and breaks the independent optional component).

### D2. Optimizulina automatic state

While automatic policy is enabled the daemon derives the unified game set and exposes a state block in `/run/tm2119-power/state.json` and CLI status, retaining existing `activity` keys:

```json
"optimizulina": {
  "active": true,
  "fullscreen": true,
  "game_scopes": ["app-gnome-lutris-123.scope"],
  "game_app_ids": ["362890"],
  "performance_apps_active": false,
  "scaling": {"active": true, "state": "applied", "error": null}
}
```

`active` means the game set is non-empty after grace; `fullscreen` means the sensor reports a focused fullscreen Optimizulina game on any monitor. Performance apps remain separate (`performance_apps_active`, existing AC-only hold). Automatic policy off makes Optimizulina inactive, stops sensor polling, and releases holds, inhibition, and fullscreen scaling. `dmem-priority` is deliberately not gated by automatic policy; it remains an independent always-on service under the umbrella, as stated in the spec and docs.

### D3. Fullscreen/focus sensor

**Extension primary sensor.** Add `GetFocusedWindowState` to `org.tm2119.PowerProfile`, returning `(b fullscreen, u pid, s wm_class)` with `(false, 0, "")` when no window is focused. It uses `global.display.focus_window`, `window.is_fullscreen()`, `get_pid()`, and `get_wm_class()`, defensively handling null/missing windows. It reports facts only; it never changes display state.

**Daemon side.** Call it through the existing desktop-user `gdbus` path (`run_as_desktop`), map the PID via `/proc/<pid>/cgroup` to its app-slice scope, and require that scope to be in the Optimizulina game set. No geometry comparison is needed: the sensor's `fullscreen` result is any monitor; scaling activation separately requires the single-built-in-monitor display layout.

**X11 fallback.** When the extension/method is unavailable or fails, inspect the focused X11 window with `wmctrl -lpGx` and `xprop -id <win> _NET_WM_STATE _NET_WM_PID` under a desktop-user environment (`DISPLAY` plus an Xauthority discovered under `/run/user/<uid>/.mutter-Xwaylandauth.*`), never root's environment. Apply the same PID-to-scope and game-set checks. This covers XWayland/Proton titles when the extension is unavailable; if neither source answers, log and do not enable scaling.

**Polling budget.** Poll at a bounded interval (target 0.5–1 s) only while `optimizulina.active` is true and automatic policy is on, regardless of whether the scaling switch is on (state must be accurate with the default-off switch). Stop when the game ends/inactive or automatic policy is off; idle paths keep their existing no-helper behavior. Each sensor call uses a short timeout (<=1 s), never overlaps a previous in-flight call, and logs unavailability rate-limited. A hung sensor or desktop helper must not block PPD/UPower policy handling. Cache `gdctl show` layout and refresh it around transitions rather than running it every poll. If the sensor becomes unavailable while scaling is applied, fail safe: restore the saved prior scale and log (do not leave the desktop at 100%).

### D4. Fullscreen fractional-scaling controller and shared display layout

Add `FullscreenScalingController` (`power/tm2119_power/display_scaling.py`) and a shared display-layout helper used by both it and `RefreshController`.

**Shared display layout helper (also fixes existing refresh multi-monitor handling):**

- Parse `gdctl show` into all logical monitors and physical connectors with mode, scale, transform, x, y, primary, and connector membership.
- Every `gdctl set` call re-emits every logical monitor and connector, not only the built-in one. `--primary` is set for the primary logical monitor; omitting other monitors is never allowed. `gdctl set` stays non-persistent.
- Ownership split: refresh owns the built-in monitor's mode; scaling owns its scale. Each controller reads the current layout and modifies only its own field; neither replays a stale full layout over the other's field. `RefreshController` stores only the previous mode it must restore (not a full layout snapshot), and every restore composes from the current layout. Serialize display writes in the daemon/side-effect coordinator.
- Update existing refresh tests/fixtures and `migration`/uninstall restore paths to use the shared helper; add multi-monitor/non-primary and combined refresh+scaling tests.

**Scaling state machine:**

1. Apply whenever ALL hold and the controller is neither `applied` nor `overridden`: switch on, automatic policy on, `optimizulina.fullscreen` true, display layout is a single logical monitor containing the built-in connector, built-in scale is fractional (non-integer). This includes enabling the switch or policy mid-game and startup with a fullscreen game already running. Save exact prior scale in runtime state, set scale 1 with the shared layout helper preserving mode/transform/position/primary, then mark applied. If scale is already integer, no-op. If `gdctl` fails, save pending/error state and retry without blocking policy.
2. Latch `applied` so polling does not re-run `gdctl` while fullscreen stays true. Compare only the owned scale: if the observed built-in scale differs from 1 while applied, treat it as a manual user change, clear saved state, mark `overridden`, and do not re-apply or restore for that fullscreen session. Mode changes made by refresh are not overrides. Clear `overridden` when fullscreen is lost, the game ends, or the switch is toggled off.
3. Restore saved prior scale (and monitor target) via the shared layout helper, preserving current mode/transform/position/primary from refresh/current state, on fullscreen/focus loss, sensor unavailable, game inactive/exit after grace, switch off, automatic policy off, service stop, uninstall, or stale-state startup reconciliation. Clear state after success; keep pending/error and retry on failure. `monitors.xml` is never written; startup reconcile restores if current scale is still 1 or clears stale state otherwise. Extend the existing stop/uninstall restore path (including `migration`/desktop-user handling) to include saved scaling state.
- Multi-monitor configurations skip scaling entirely (state `fullscreen` may still be true); no built-in/multi-monitor coordinate matching is required. Preserve built-in single-monitor targeting.

### D5. Config, preferences, and documentation

Add `game_disable_fractional_scaling` as an opt-in boolean with default `false`, validation, prefs switch and description explaining the brief display reconfiguration and AC/battery behavior; read via the existing policy config/API, not a second store. Update exposed-settings/status tests.

Deliver docs in the organized layout: create `docs/architecture/optimizulina.md` (classification map incl. reactive runtime, dmem, RADV/provisioning, game OSD; unified game set incl. Flatpak/Steam marker rules; state; sensor; scaling; dmem independence/detection settings; boundaries); update the organized `docs/architecture/{overview,firmware-hotkey-ppd,install-and-state}.md` for the new modules, bounded polling exception, and runtime state keys; update `docs/user/{configuration,usage,troubleshooting}.md`, `docs/maintenance/{repo-map,testing,changing-the-project}.md`, `docs/operations/dmem-game-vram-priority.md`/`dmem-priority/README.md`, README/docs index links, and extension install docs as needed. Each task group lands its own docs/tests; no stale paths or root-level duplicates. Spec deltas cover `optimizulina`, `activity-power-policy`, and `power-policy-installation` (extension method, uninstall scaling restore/recovery).

### D6. Native-scaling trial and rollout

Document (do not execute) the user-approved trial procedure in the Optimizulina/troubleshooting docs: save `gsettings get org.gnome.mutter experimental-features`, enable `xwayland-native-scaling` (and `scale-monitor-framebuffer` if needed), log out/in, launch a fullscreen game, compare sharpness/performance, and revert the saved value. The toggle remains the fallback regardless of trial outcome. Rollout is separate: root `./install.sh` only with user consent after review; the dmem component copy is redeployed only with explicit consent and its reboot caveat; no live service restart/reboot occurs during implementation/tests. Rollback: revert + reinstall/uninstall; transient display scaling falls back on logout/reboot.

## Risks / Trade-offs

- **Display reconfiguration during alt-tab/focus changes** -> default-off switch; fake-`gdctl` state-machine tests and a user-approved live check; latch; restore on loss; manual override wins; single-monitor restriction.
- **Stale/conflicting side-effect state** -> shared layout helper with field ownership, non-persistent writes, state persisted for stop/uninstall/startup reconcile, combined refresh+scaling tests.
- **Sensor/extension failure or hang** -> X11 fallback, short non-overlapping timeouts, bounded polling only while a game is active, fail-safe restore on loss, hung-sensor test.
- **dmem dependency/ownership** -> self-contained installed copy with its own lifecycle; no root-uninstall breakage; live service still untouched; tests use fake paths; deployment requires explicit consent.
- **Game-set unification changes behavior** (launcher/Wine games now hold/inhibit/low-battery/dmem; Flatpak marker handling; helpers excluded; performance apps separate) -> explicit detection rules, fixtures for each spec scenario, grace/handoff tests, documentation.
- **Multi-monitor and primary flags** -> shared helper emits all monitors and primary; tests; scaling skips multi-monitor so state cannot mismatch; refresh behavior covered by modified requirement/test.
- **Shared dmem settings reload divergence** -> both reload on config change; invalid-value tests; document that dmem detection settings affect all Optimizulina reactions.
- **Scope creep** -> this change runs on the organized baseline; only Optimizulina/sensor/scaling/shared-display/docs edits; organize archive/cleanup stay in its change.

## Migration Plan

1. Finish and merge `organize-project-structure` first; confirm the organized docs, link tests, `dmem-priority/` component, and archived specs are on the baseline.
2. Implement this change on a branch from that baseline; run unit/fake-`gdctl`/headless/doc tests, strict validation, and review the diff.
3. With explicit user approval, deploy via root `./install.sh`; redeploying the changed dmem component is separate and requires explicit consent/reboot caveat. Live validation of fullscreen scaling uses the user's desktop.
4. The `xwayland-native-scaling` trial is a separate user-approved logout/login step; record observations and revert the experimental-flags setting; keep the toggle fallback.
5. Roll back by reverting commits and reinstalling, or via uninstall/restore; non-persistent display config means logout/reboot is the final display fallback.

## Open Questions

None blocking. The exact poll interval (within the bounded target), helper function names, and test fixture shape are implementation details; the native-scaling trial outcome does not change the required toggle/fallback behavior.
