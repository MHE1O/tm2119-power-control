# Tasks

## 1. Preserve monitor properties through the shared display layout helper

- [x] 1.1 Extend `display_layout.py` with `color_mode`/`rgb_range` on `ConnectorInfo` and parse them from the per-monitor properties in `gdctl show -p` (`color-mode ⇒ …`, `rgb-range ⇒ …`; tolerate ASCII arrows; absent → `None`); make `combine_display_layouts` keep properties from the `show -p` layout while merging modes. Switch live discovery in `FullscreenScalingController` and `RefreshController` from `gdctl show` to `gdctl show -p` (refresh keeps `show --modes` for modes). Update any test fakes that match `["show"]` to `["show", "-p"]`. Add parser/combine tests for `bt2100`/`auto`, absent properties, and multi-monitor color modes; verify targeted display/refresh tests pass.
- [x] 1.2 Make `build_gdctl_layout_args` emit per-monitor `--color-mode` and `--rgb-range` (after `--mode`, when present), and audit the legacy `build_gdctl_set_args`/`parse_gdctl_show` helpers and all `gdctl set` callers so no live write path can drop them. Add stateful-`gdctl` tests: scaling apply/restore preserves `color-mode bt2100`/`rgb-range auto`; refresh apply/restore preserves them while switching mode; a user HDR change during a session is respected on restore; multi-monitor/per-monitor properties are preserved. Verify `test_display_scaling`, `test_side_effects`, `test_daemon`, `test_migration` pass.

## 2. Docs and integration verification

- [x] 2.1 Document HDR/color-mode/RGB-range preservation, the `gdctl show -p` discovery, and the opt-in switch state in `docs/architecture/optimizulina.md`, `docs/user/usage.md`, `docs/user/troubleshooting.md` as applicable, and update `docs/maintenance/testing.md` test map/count. Verify docs/link tests pass and no doc claims HDR/color mode is dropped.
- [x] 2.2 Run the full test suite, strict OpenSpec validation (`openspec validate --all --strict`), docs/link checks, and `git diff --check`; confirm no remaining live `gdctl set` path omits properties and all tasks/tests pass. Do not deploy or touch live display/game state.

## Workflow follow-up

- Lead reviews the diff/tests and merges; reinstalls via root `./install.sh` (user-approved) and runs the live Black Mesa acceptance with `game_disable_fractional_scaling` already true: scaling applies automatically, `gdctl show -p` keeps `color-mode bt2100`/`rgb-range auto` at scale 1, then Black Mesa is closed after testing and the prior scale plus HDR are restored with no game process left. Then archive `preserve-hdr-in-display-writes` to sync the requirement.
- Separate follow-up (not in this change): Steam helper-scope classification (`steam-runtime-launch-client`/`steam-runtime-supervisor` in `app-gnome-steam-*` scope) and any decision to change the opt-in scaling default.
