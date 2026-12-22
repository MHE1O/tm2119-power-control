# Design

## Context

Live validation on 2026-12-20 showed fullscreen scaling applying cleanly (scale `1`, Black Mesa fullscreen/focused, profile performance, dmem protection), but HDR was dropped: `gdctl show -p` reports `color-mode bt2100` and `monitors.xml` contains `<colormode>bt2100</colormode>` for eDP-1, yet the helper's complete `gdctl set` command emitted only mode, scale, transform, position, primary status, and monitors. Because `gdctl show` without `-p` does not print `color-mode`/`rgb-range`, the parser never learned them and the transient scale-1/restore writes fell back to the default SDR color mode. The current live display is back at scale `1.6666666269302368` and `color-mode bt2100`; no game is running.

The earlier user report that a first Black Mesa launch did not apply scale 1 happened before the opt-in `game_disable_fractional_scaling` switch was enabled (state and `SetPolicy` showed it was false until the test enabled it). It is now `true` and persisted in `/etc/tm2119-power/policy.conf`; the next launch should apply automatically without a mid-game toggle. That default-off opt-in behavior is unchanged by this change.

## Goals / Non-Goals

**Goals:**

- Preserve each monitor's `color-mode` and `rgb-range` in every complete display write used by fullscreen scaling and 60 Hz refresh, on apply and restore.
- Keep the shared helper as the single display-layout reader/writer; read properties via `gdctl show -p`.
- Prove HDR (`bt2100`) survival with parser/builder/controller/daemon tests, then live-verify with Black Mesa and close the game after testing.

**Non-Goals:**

- Changing the opt-in default of `game_disable_fractional_scaling` (now enabled/persisted live).
- Fixing the separate Steam-helper-scope classification issue observed during the launch test; that remains a separate follow-up.
- Changing `xwayland-native-scaling`, dmem, profile/hold logic, or other display fields beyond color/RGB preservation.
- Live deployment inside the fix subagent; Lead performs deploy and the Black Mesa acceptance run.

## Decisions

### D1. Parse monitor properties from `gdctl show -p`

Extend `ConnectorInfo` in `power/tm2119_power/display_layout.py` with `color_mode: str | None` and `rgb_range: str | None`. `parse_display_layout` parses the per-monitor properties block lines (`color-mode ⇒ bt2100`, `rgb-range ⇒ auto`, also tolerating `=>`/`->` for fixtures); missing/unknown properties stay `None` so the builder omits them rather than guessing. `combine_display_layouts` keeps the properties from the `show -p` side while merging modes from `show --modes`.

Change live discovery to request properties:

- `FullscreenScalingController.discover()` calls `gdctl show -p`.
- `RefreshController.discover()` calls `gdctl show -p` and `gdctl show --modes`, then combines them.

The default `gdctl show` output omits properties, so no live caller may rely on it for layout writes. Update test fakes that match `["show"]` to match `["show", "-p"]` and add parser tests for `bt2100`/`auto`, missing properties, and multi-monitor color modes.

### D2. Re-emit color mode and RGB range in every complete layout write

`build_gdctl_layout_args` emits `--color-mode <value>` and `--rgb-range <value>` per connector in the monitor-options section (after `--mode`) when the parsed values are present. This is the shared builder for scaling apply/restore (`FullscreenScalingController._apply_layout`) and refresh apply/restore (`RefreshController._apply_mode`), so every live write preserves them. The legacy `build_gdctl_set_args`/`parse_gdctl_show` compatibility helpers are audited and, if still reachable, updated to carry the fields; grep confirms no other live `gdctl set` path exists.

Controllers always read the current layout before writing, so a user changing HDR during a session is respected: scaling's restore and the 2 s re-check re-emit the *current* color mode/RGB range (not a stale saved value), and the manual-override check still compares only the scale. Refresh likewise emits the current properties when switching modes. `monitors.xml` remains untouched (non-persistent writes).

Add/adjust tests:

- `parse_display_layout` + `build_gdctl_layout_args`: per-monitor `--color-mode`/`--rgb-range`, omitted when absent, multi-monitor/per-monitor property preservation.
- `test_display_scaling`: fake `gdctl` state includes `color-mode bt2100`/`rgb-range auto`; scaling apply and restore emit those args and the fake display still reports `bt2100`; existing multi-monitor/manual-override/re-check tests remain green after switching fakes to `show -p`.
- `test_side_effects`: refresh apply and restore emit `--color-mode bt2100 --rgb-range auto` and preserve them (mode still changes 90→60→90 and scale remains untouched).
- `test_daemon`/`test_migration` fakes updated for `show -p`; add/adjust a daemon assertion that a fullscreen game's scaling apply/restore keeps `color-mode bt2100`; keep existing tests for scaling and refresh passing.

### D3. Documentation and live acceptance

Document the HDR/color-mode/RGB-range preservation and the `gdctl show -p` discovery in `docs/architecture/optimizulina.md` (display helper section), `docs/user/usage.md` (manual/auto scaling preserves HDR/color mode and RGB range), and `docs/user/troubleshooting.md` if it describes scaling; update `docs/maintenance/testing.md` counts/test map; keep link/reachability tests green. Clarify that the fullscreen scaling switch is opt-in and that it is currently enabled/persisted on this laptop.

**Lead-only acceptance after merge/reinstall:** verify the switch is `true`; launch Black Mesa fullscreen; confirm `Optimizulina: active/fullscreen`, scaling applies automatically without a mid-game toggle, and `gdctl show -p` still reports `color-mode bt2100`/`rgb-range auto` with `Scale: 1.0`; then close Black Mesa after testing, confirm no `bms.exe`/game process remains, and verify the prior scale `1.6666666269302368` and `color-mode bt2100` are restored. No reboot/logout, dmem changes, or default changes.

## Risks / Trade-offs

- **Property output shape/variance** -> parse both Unicode/ASCII arrows, keep unknown values `None` and omit them; test with the real `gdctl show -p` structure observed live (properties nested under `Properties:`).
- **`show --modes` lacks properties** -> `combine_display_layouts` keeps the `show -p` connector's color fields while merging modes; add a combine test.
- **Other live gdctl writers** -> audit all `gdctl set` builders/callers; only the shared layout builder is used for refresh/scaling/migration restore; add a grep/check in verification.
- **User changes HDR mid-session** -> writes always use current layout, never a saved color mode; manual override remains scale-based; tests cover restore after current mode change.
- **First-launch auto apply** -> no code change; live acceptance launches with the switch already true to prove automatic activation; final report explains the earlier default-off run and offers a default change only if requested.

## Migration Plan

1. Implement in a branch/worktree from main `4e59438`; run targeted tests, full suite, strict validation, docs/link checks, `git diff --check`; Lead reviews/merges.
2. Lead reinstalls via root `./install.sh` (user-approved; no dmem change needed), verifies the toggle remains true and HDR is currently `bt2100`, then runs the Black Mesa acceptance above and closes the game afterward.
3. Archive `preserve-hdr-in-display-writes` with the OpenSpec archive workflow to sync the added `optimizulina` requirement; confirm no active changes.
4. Rollback is a standard revert + reinstall; no persistent display settings are modified by the daemon (non-persistent writes; `monitors.xml` untouched).

## Open Questions

None blocking. Exact parser regex tolerance and whether the legacy dict helper needs the fields are implementation details resolved by the audit/tests; the user-facing behavior and acceptance are fixed above.
