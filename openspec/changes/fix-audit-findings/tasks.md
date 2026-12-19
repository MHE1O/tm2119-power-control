# Tasks

## 1. Fix helper-only Steam-marker false positives

- [x] 1.1 Make `optimizulina.detect_games()` authoritative in `UnifiedGameScanner.scan()`: use the detected game scopes/PIDs/UIDs/app IDs/`pid_scopes` and consistent `used_fallback` metadata; do not let raw `SteamScanner` results re-admit helper-only scopes carrying `SteamAppId`/`SteamLaunch` markers. Add regression tests for a helper-only Lutris scope with `SteamAppId=730` (both `detect_games().active` and `UnifiedGameScanner().active` false) and a parity test against dmem's game-scope set; verify the targeted `test_optimizulina`/`test_activity`/`test_dmem_daemon` tests and the existing Steam marker, fallback, grace, perf-app, and status tests pass.

## 2. React to display-layout changes and protect manual overrides

- [x] 2.1 Add a bounded layout re-evaluation while a focused fullscreen game is active and `game_disable_fractional_scaling` + automatic policy are enabled: re-run the reconcile path at most once per interval (default 2 s) using an injectable clock, reset/stop when fullscreen, game, switch, or policy ends, and never poll/re-apply while idle or on unchanged state. Add a daemon test with a stateful `gdctl` that starts multi-monitor + fullscreen (skipped), changes to single-built-in while fullscreen stays true, advances the clock, and verifies scale 1 is applied; also assert no repeated profile/OSD/gdctl writes on unchanged state and no idle helpers. Verify targeted daemon tests pass.
- [x] 2.2 Make the manual-scale override latch failure-safe in `FullscreenScalingController`: keep an in-memory override/session latch (and pending/error status) if persisting the overridden record fails, skip apply/restore while latched, recover persistence when possible, and clear the latch when fullscreen/game/switch ends. Add a test with a store that raises `OSError` on the override save (and subsequent writes) proving the user's manual scale is not overwritten, no second `gdctl set` occurs, and a later fullscreen session behaves normally. Verify `test_display_scaling` and daemon scaling tests pass.
- [x] 2.3 Document the bounded layout re-check in `docs/architecture/optimizulina.md` and `docs/user/usage.md` (and correct the integer-scale wording and `restore_all()` attribution there); verify docs tests and link/reachability tests pass.
- [ ] 2.4 Preserve a manual scale change made while a fullscreen game is active even when scaling is not yet applied: track the built-in scale observed at the start of the current fullscreen session (integer and multi-monitor layouts included), and if a later reconcile while still fullscreen sees a different scale with no active applied record, latch the override for the session instead of applying scale 1; reset the baseline when fullscreen/game/switch/policy ends so a new session applies normally. Add daemon tests for integer-initial and multi-monitor-then-unplug manual-change cases, keep the normal multi→single and mid-game enable apply tests passing, and update the architecture/usage docs to state that manual changes are respected whenever a fullscreen game is active. Verify targeted daemon/display-scaling tests and docs/link tests pass; the existing spec manual-change scenario requires no delta.
- [ ] 2.5 Fix `restore_saved_state()`'s `_record_cleanup_pending` recovery branch so a successful delayed record clear resets `pending`/`error`/status instead of leaving stale status; add a focused test and verify `test_display_scaling` passes.

## 3. Give the X11 fallback a usable sensor budget

- [x] 3.1 Split the `FullscreenSensor.read()` timeout budget so the extension receives at most a bounded share (e.g. `min(budget*0.5, 0.4)` for the default 0.8 s) and X11/EWMH gets a positive remaining share when the extension times out or is slow; keep total latency bounded by the caller timeout and reads non-overlapping. Add a test with a sleeping/timing-out extension and a working X11 source asserting fallback is called and total stays within budget, while preserving the extension-fast and both-fail tests. Verify `test_fullscreen_sensor` tests pass.

## 4. Stabilize the RADV provisioning test harness and fix docs/commands

- [x] 4.1 Fix `tests/test_provision_radv.py` mock `rpm2cpio`/extraction stubs to match artifact basenames or explicit arch fields instead of the whole temp path (`*32*`, `*i386*`, `*i686*`, `*lib32*`). Add a deterministic regression with a temp-root path containing `32` (and/or `i686`) and verify the provisioning tests pass under `TMPDIR=/tmp/tm2119_audit_32`; confirm production `find_extracted_driver` still prefers `lib64`/`x86_64` paths before fallbacks and needs no behavior change; report the check.
- [x] 4.2 Fix remaining docs/commands: point the `docs/architecture/overview.md` Optimizulina capability row at `openspec/specs/optimizulina/spec.md`; change `dmem-priority/README.md` verification to `bash -n` each script (`bash -n dmem-priority/install.sh && bash -n dmem-priority/uninstall.sh` or a loop); verify docs/link tests pass and run the corrected command. Confirm the `optimizulina.md` integer-scale/`restore_all()` fixes from 2.3 and the layout re-check description are present.

## 5. Integration and final verification

- [ ] 5.1 Run the normal full suite, the affected provisioning test under a `TMPDIR` containing `32`/`i686`, strict OpenSpec validation for the change and all specs, docs/link checks, `bash -n` on changed scripts, and `git diff --check`; update `docs/maintenance/testing.md` test map/count; verify all pass.
- [ ] 5.2 Final check: verify `openspec status --change fix-audit-findings` artifacts/tasks are complete, working tree contains only expected fixes, and live dmem hashes/service, `monitors.xml`, display scale, and installed detector/lib absence are unchanged from baseline; report results.

## Workflow follow-up

- Lead reviews the diff and test evidence, merges, then archives `fix-audit-findings` with the OpenSpec archive workflow to sync the added `optimizulina` scenario; no live deployment is part of this change.
