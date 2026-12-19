# Proposal

## Why

A read-only `openspec-explore` audit of `main` after the Optimizulina implementation found real defects that tests did not catch: helper-only scopes carrying inherited Steam markers still enter the power daemon's game set (while dmem rejects them, violating the one-game-set contract); fullscreen scaling is not re-evaluated when the display layout becomes single-built-in while fullscreen stays true (e.g. external monitor unplugged mid-game); a timed-out extension sensor consumes the whole budget so the X11 fallback is never tried; the RADV provisioning test stub is path-dependent and flakes when `TMPDIR` contains `32`/`i686`; the manual-override latch can be lost on a runtime-store write failure and let a later reconcile overwrite the user's manual scale; and several documentation/verification commands disagree with the code.

## What Changes

- Make `optimizulina.detect_games()` authoritative in `UnifiedGameScanner`: helper-only scopes carrying Steam markers are never games, and the power daemon's game scopes/app IDs/PIDs/UIDs match dmem's shared set. Add regression and parity tests.
- Re-evaluate fullscreen scaling at a bounded interval while a focused fullscreen Optimizulina game is active and the scaling switch is enabled, so layout changes (such as unplugging an external monitor) apply scale 1 without waiting for an unrelated power/profile/activity event; stop when fullscreen or the switch/policy ends and do not poll while idle. Preserve a manual scale change made while fullscreen even when scaling was not yet active (integer initial scale or multi-monitor layout), and add the matching spec scenario.
- Split the fullscreen sensor's timeout budget between the extension and X11/EWMH fallback so an extension timeout still leaves time for fallback, while keeping total latency bounded and non-overlapping.
- Make the manual-scale override latch failure-safe: if runtime-state persistence fails, retain an in-memory override latch and pending/error state so a later reconcile cannot re-apply scale 1 over the user's manual scale.
- Fix the RADV provisioning test stubs to key off artifact basenames/architecture instead of the temp-root path, and add a regression covering a `TMPDIR`/path containing `32`/`i686`; production `provision-fixed-radv.sh` behavior is not changed.
- Correct documentation and verification commands: integer-scale wording, `restore_all()` attribution, the stale overview capability link to the synced spec, and the `bash -n` command for both dmem scripts; document the bounded layout re-check.
- **Out of scope:** live deployment, the logout-required `xwayland-native-scaling` trial, new features/config keys, dmem live changes, and unrelated refactors.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `optimizulina`: add a scenario to `Fullscreen fractional-scaling activation` for a display-layout change that occurs while a fullscreen game remains focused; existing detection, fallback, and manual-override requirements already define the corrected behavior.

## Impact

- **Runtime code:** `power/tm2119_power/{activity,daemon,fullscreen_sensor,display_scaling}.py`.
- **Tests:** `tests/test_optimizulina.py`, `tests/test_activity.py`, `tests/test_daemon.py`, `tests/test_fullscreen_sensor.py`, `tests/test_display_scaling.py`, `tests/test_provision_radv.py`, docs/link tests; full suite.
- **Docs/specs:** `docs/architecture/{optimizulina,overview}.md`, `docs/user/{usage,troubleshooting}.md` if needed, `dmem-priority/README.md`, `docs/maintenance/testing.md`; new `optimizulina` spec delta synced on archive.
- **Live system:** unchanged; no install, service, cgroup, display, or dconf changes.
