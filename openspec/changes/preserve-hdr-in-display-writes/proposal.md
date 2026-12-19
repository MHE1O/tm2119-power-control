# Proposal

## Why

During the live fullscreen validation on 2026-12-20, setting the built-in display scale to `1` disabled the user's HDR: the built-in panel was using MUTTER color mode `bt2100` (HDR), but the shared display-layout helper built complete `gdctl set` commands from only mode, scale, transform, position, primary status, and connectors. It neither read `color-mode`/`rgb-range` (which `gdctl show` without `-p` does not print) nor re-emitted them, so the transient scale-1 configuration fell back to the default SDR color mode. The same omission affects the 60 Hz refresh path and all restore paths that go through the shared helper. The user also reported that their first Black Mesa launch did not apply scale 1; that happened before the opt-in `game_disable_fractional_scaling` switch was enabled (it is now enabled and persisted, so the next launch should apply automatically — live verification below).

## What Changes

- Read monitor properties with `gdctl show -p` in the fullscreen-scaling and refresh discovery paths, parse each monitor's `color-mode` and `rgb-range`, and carry them in the shared display-layout model.
- Re-emit `--color-mode` and `--rgb-range` for every monitor in complete `gdctl set` layouts used by fullscreen scaling, 60 Hz refresh, apply, and restore, alongside mode, scale, transform, position, primary status, and all logical monitors; audit any other live `gdctl set` builder so no path drops these properties.
- Add parser/builder tests and stateful-`gdctl` tests proving `bt2100` HDR and `rgb-range` survive scaling apply/restore and 60 Hz refresh apply/restore; update docs/test map.
- **Live verification (Lead, after merge/deploy):** with the opt-in switch already enabled, launch Black Mesa fullscreen and verify scaling applies automatically without a mid-game toggle, `color-mode bt2100` remains reported by `gdctl show -p` while scale is `1`, then close Black Mesa after testing and verify the prior scale and `bt2100` HDR are restored and no game process remains.
- **Out of scope:** changing the opt-in default of `game_disable_fractional_scaling` (the first-launch report was the pre-enable default-off period; it is now enabled/persisted live), Steam helper-scope detection, `xwayland-native-scaling`, live deployment inside the fix subagent, and unrelated features.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `optimizulina`: add a requirement/scenarios that display configuration writes for fullscreen scaling and 60 Hz refresh preserve every monitor's color mode (including `bt2100` HDR) and RGB range across apply and restore.

## Impact

- **Runtime code:** `power/tm2119_power/display_layout.py`, `side_effects.py` (refresh discovery), `display_scaling.py` (scaling discovery), possibly legacy builder compatibility.
- **Tests:** display-layout/parser tests, `tests/test_display_scaling.py`, `tests/test_side_effects.py`, `tests/test_daemon.py`, docs/link tests; full suite.
- **Docs/specs:** `docs/architecture/optimizulina.md`, `docs/user/usage.md`/`troubleshooting.md` (HDR preservation and opt-in launch note), `docs/maintenance/testing.md`; `optimizulina` spec delta synced on archive.
- **Live system:** Lead-only after merge — root reinstall and a Black Mesa fullscreen validation; the game is closed after testing; no reboot/logout and no dmem changes.
