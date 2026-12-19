# Design

## Context

See `proposal.md` for the audit findings. This change sits on current `main` (`ac5ed5c`) after `organize-project-structure` and `optimizulina-fullscreen-scaling`. Existing specs already require helper-only exclusion, X11 fallback, manual-override respect, and single-built-in activation; only the mid-session layout re-evaluation gets an explicit new scenario. No live system or deployment changes are part of this design.

## Goals / Non-Goals

**Goals:**

- Make the power daemon's game set authoritative and identical to dmem's helper-only exclusions.
- React to display-configuration changes while a fullscreen game remains focused, without idle polling or an unrelated trigger.
- Keep the fullscreen sensor bounded while giving the X11 fallback a usable budget after an extension timeout.
- Preserve the user's manual scale choice even when runtime-state persistence fails.
- Make the provisioning test harness deterministic under any `TMPDIR` path and fix stale docs/commands.

**Non-Goals:**

- Live deploy, `xwayland-native-scaling` trial, new config keys, new features, or changing production RADV driver selection.
- Broad refactors of the daemon/D-Bus architecture; no new session-bus dependency.
- Changing the existing single-built-in activation rules beyond the added layout-recheck behavior.

## Decisions

### D1. `detect_games()` is authoritative in `UnifiedGameScanner`

`optimizulina.detect_games()` already classifies each scope with full helper exclusions, Steam markers/fallback, launcher globs, and Wine/Proton processes. `UnifiedGameScanner.scan()` currently unions raw `SteamScanner` output, which re-admits helper-only scopes (e.g. `lutris-wrapper`/`wineboot` with an inherited `SteamAppId`). Change it so the detected result is the source of truth for `active`, `game_scopes`/`scopes`, `app_ids`, `pids`, `uids`, and `pid_scopes`; keep the `SteamActivityTracker`/`SteamActivity` interface and any Steam fallback metadata (`used_fallback`) derived consistently with the detected set. Keep `SteamScanner` as a compatibility helper for its existing tests, but do not let it add scopes/pids/IDs outside the detected game set. Add a regression with a helper-only Lutris scope carrying `SteamAppId=730`, asserting both `detect_games().active == False` and `UnifiedGameScanner().active == False` (and parity with the dmem path); re-run existing Steam marker/fallback/grace tests.

### D2. Bounded layout re-evaluation while fullscreen stays true

The daemon already reconciles on sensor boolean changes, activity, PPD/UPower, config, and retry events, but not when the display layout changes while `fullscreen` stays true (external monitor unplugged mid-game). Add a bounded re-check inside the existing fullscreen polling path: when automatic policy is on, a game is active, the sensor reports a focused fullscreen game, and `game_disable_fractional_scaling` is enabled, trigger a reconcile at most once per interval (default 2 s) so `FullscreenScalingController` re-reads the current `gdctl` layout and applies/restores as needed. Conditions ending (game inactive, fullscreen false, switch/policy off, stop) reset/stop the schedule; idle paths spawn no helpers; repeated checks with unchanged state must not re-apply the profile, re-announce OSD, or rewrite display config. Use an injected/mockable clock in tests. Add a daemon test with a stateful `gdctl` that starts multi-monitor + fullscreen game (skipped), switches to single-built-in while the sensor result stays fullscreen, advances the clock, and verifies scale 1 is applied; also assert no layout/helper work when idle or after fullscreen/switch ends.

**Manual change while scaling is inactive.** The re-check must not overwrite a scale the user changed manually during the fullscreen session even when scaling was never applied (e.g. an integer initial scale such as 2, or a multi-monitor game where the built-in scale is changed). Track the built-in scale observed at the start of the current fullscreen session in `FullscreenScalingController` (including integer and multi-monitor layouts, where no record is applied). If a later reconcile while still fullscreen sees a different built-in scale and no active applied record, treat it as a manual change, latch the override for that session using the same failure-safe latch, and do not apply scale 1. Reset the baseline when fullscreen is lost, the game ends, or the switch/policy is disabled so a later fullscreen session applies normally. Add daemon tests for the integer-initial and multi-monitor-then-unplug manual-change cases; keep the normal multi→single and mid-game switch/policy-enable apply tests passing.

### D3. Fullscreen sensor budget split

`FullscreenSensor.read()` gives the extension the entire remaining budget; if it hangs until the timeout, X11 gets zero time. Allocate the bounded total (default 0.8 s) so the extension receives at most a portion (e.g. `min(budget * 0.5, 0.4)`), then give the X11 source the remaining positive budget (or an explicit share) so a slow/hanging extension still falls back to `wmctrl`/`xprop`. Keep total latency bounded by the caller's timeout, avoid overlapping reads, and keep per-command timeouts within the X11 share. Add a test where the extension sleeps for its timeout and the X11 source returns a fullscreen game, asserting the X11 fallback is called and the total stays within the configured bound; preserve the existing extension-fast and both-fail tests.

### D4. Manual-override latch survives state-store failure

In `FullscreenScalingController`, when the observed built-in scale differs from applied 1 while fullscreen, the controller currently clears the active record then saves an `overridden` record; if that write raises, no latch remains and the next reconcile may re-apply scale 1 over the user's manual value. Make the override latch failure-safe: record an in-memory override/session latch before/while persisting, treat a store write failure as pending/error without discarding the latch, skip apply/restore while the latch is active, and clear it only when fullscreen is lost, the game ends, or the switch is toggled off. If persistence recovers, attempt to reconcile the stored record cleanly. Add a test with a store that raises on the override save (and on subsequent writes if needed) proving no second `gdctl set` occurs, the manual scale stays, status reflects the override/pending error, and a later fullscreen session behaves normally. Also make `restore_saved_state()`'s `_record_cleanup_pending` recovery branch clear `pending`/`error` when a delayed record clear succeeds (currently it returns `True` while leaving stale status), with a focused test.

### D5. RADV provisioning test harness path independence

The `rpm2cpio`/extraction stubs in `tests/test_provision_radv.py` classify artifacts with full-path patterns (`*32*`, `*i386*`, `*i686*`, `*lib32*`), so a random temp root containing `32` can make the 64-bit candidate extract the 32-bit payload, causing a false post-provision hash failure. Match the artifact basename/arch field instead of the whole temp path (for RPM/Deb/package artifacts as appropriate; use the harness's explicit fake-arch variables where available), and mirror this in the other extraction stubs. Add a deterministic regression that runs a provisioning scenario with a temp root path containing `32` (or prefix the harness temp dir with a `32` marker) and verify it passes. Confirm production `scripts/provision-fixed-radv.sh` already prefers `lib64`/`x86_64` paths before fallbacks and needs no behavior change; record that check in the task report.

### D6. Documentation and command corrections

Fix the audit's doc/command mismatches: `docs/architecture/optimizulina.md` must say an *integer* scale such as 1 or 2 is left unchanged; attribute service-stop `restore_all()` to `SideEffectCoordinator` (the controller exposes `restore_saved_state()` and is driven by the coordinator); add the bounded layout re-check description to the architecture/usage docs; point the `docs/architecture/overview.md` capability row at `openspec/specs/optimizulina/spec.md`; change the `dmem-priority/README.md` verification command to `bash -n` each script (`bash -n dmem-priority/install.sh && bash -n dmem-priority/uninstall.sh` or a loop). Update docs tests only if assertions need to follow; keep link/reachability checks green.

## Risks / Trade-offs

- **Extra `gdctl show` during fullscreen while the switch is on** -> bounded re-check interval (default 2 s), only while a focused fullscreen game + switch + automatic policy are active; no idle helpers; tests assert no apply/reannounce on unchanged state. A display-config D-Bus subscription was considered but rejected to avoid new session-bus plumbing and keep the root daemon's existing architecture.
- **Sensor budget split reduces extension time** -> keep the total <= caller timeout and give each source enough for its fast D-Bus/`wmctrl` path; tests cover extension-fast, extension-timeout, and both-fail.
- **Override latch memory vs persistence** -> in-memory latch is cleared when the fullscreen session ends; if the store recovers while still fullscreen, persist the overridden state; tests cover failing and recovering stores.
- **Test stub changes** -> stubs simulate package managers; keep real extraction/provisioning code untouched and verify with a path containing `32` plus the full suite.
- **Behavior/doc drift** -> add/update tests and doc assertions for the corrected wording and new re-check scenario; no spec changes beyond the one added scenario.

## Migration Plan

1. Implement on a branch/worktree from current `main` (`ac5ed5c`), run targeted tests, full suite (including a `TMPDIR` containing `32`), strict OpenSpec validation, docs/link checks, and `bash -n` on modified scripts.
2. Lead reviews the diff/tests and merges; no live install/service/display/dconf action is part of this change.
3. Archive `fix-audit-findings` with the OpenSpec archive workflow after review to sync the `optimizulina` spec scenario; confirm no active changes remain.
4. Rollback is a normal revert of the fix commit; no persistent or live state is changed.

## Open Questions

None blocking. The exact re-check interval (bounded, default around 2 s) and the extension/X11 budget split (bounded by the existing 0.8 s caller timeout) are implementation details testable against the scenarios.
