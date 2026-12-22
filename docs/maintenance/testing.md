# Testing

## Commands and baseline

Run the whole suite from the repository root:

```sh
python3 -m unittest discover -s tests
```

Run one module or class while iterating:

```sh
python3 -m unittest tests.test_docs tests.test_docs_links -v
python3 -m unittest tests.test_install.ServiceUnitTests -v
```

OpenSpec validation is separate from the unit suite:

```sh
openspec validate --all --json
openspec list --json
```

**Observed baseline (2026-12-20, `preserve-hdr-in-display-writes` worktree, Python
3.14.10):** 409 tests passed (`Ran 409 tests in 18.038s`). The previous
`fix-audit-recheck` baseline was 405 tests. Runtime varies with machine load; treat
~16–30 s as the current baseline. The suite needs no root and never modifies the live
system, services, cgroups, drivers, or out-of-repo files.

Optional tools affect only conditional tests, which skip with a clear reason when
unavailable:

- `bash` + ELF utilities for the `test_cu_fix` ELF fixture tests;
- `dkms` and `/lib/modules/$(uname -r)/build` for the sandboxed DKMS build test;
- `dbus-python` for the real D-Bus object test in `test_dbus_api`;
- Python `dbus`/`gi` runtime modules for `test_policy_components`;
- `iasl` for the SSDT compilation test in `test_install`;
- `gjs` for the JavaScript syntax/prefs behavior tests in `test_ui_install`.

## Headless GNOME Shell checks

The real extension sensor/prefs load and the fullscreen-scaling path are checked
outside the unit suite in an isolated headless GNOME Shell session, following
`/home/mhe10/.omp/agent/managed-skills/headless-gnome-shell-testing/SKILL.md`:

- Start one isolated `gnome-shell --headless --wayland --no-x11` under
  `dbus-run-session` with a temporary private `HOME`/`XDG_RUNTIME_DIR`/
  `XDG_CONFIG_HOME`/`XDG_DATA_HOME` and a virtual/mock monitor; install the extension
  into that temporary XDG data directory; never reuse the live display, bus, dconf,
  or extension directory.
- Verify `GetFocusedWindowState` through the private session bus for a focused
  fullscreen test window, a windowed focused window, and no focused window
  (`(false, 0, "")`), and verify the extension loads without JS errors.
- Verify the prefs switch for `game_disable_fractional_scaling` is built with its
  title/subtitle and default-off state, including via the deterministic GJS harness
  used by `test_ui_install` (stubbed D-Bus) and a real `gnome-extensions prefs` load
  check.
- Confirm no live `monitors.xml`, dconf, display scale, or extension files changed,
  and clean up test processes/temp dirs afterwards. The `xwayland-native-scaling`
  trial is a separate user-approved logout step and is never part of automated tests.

Observed on 2026-12-19 in this worktree: all headless checks passed — the extension
reported `(false, 0, '')` with no focused window, `(false, pid, 'org.tm2119.TestGame')`
for a focused windowed game, `(true, pid, 'org.tm2119.TestGame')` when fullscreen,
`(false, pid, ...)` again after unfullscreen, `(false, 0, '')` after closing, and
`(true, pid, 'org.tm2119.OtherApp')` for a second fullscreen app. The real
`gnome-extensions prefs xiaomi-power-osd@mhe10` window opened as `TM2119 Power Profile
OSD` with no JS errors, and the real Adw/Gtk prefs harness found the default-off
fractional-scaling switch, saved a toggle, and rendered `Optimizulina:` and
`Fullscreen scaling:` status lines. No live display/dconf/extension changes or leftover
test processes/temp dirs remained.

## Test-only environment overrides

Tests point helpers at sandbox fixtures through environment variables. These are for
tests only; unset them for normal installs and never point them at live files:

- RADV helper/provisioning: `TM2119_RADV_DRIVER_PATHS`, `TM2119_RADV_DRIVER`,
  `TM2119_RADV_FIXED_MANIFEST`, `TM2119_VULKANINFO`, `TM2119_PACKAGE_MANAGER`,
  `TM2119_RADV_PATCHED_DIR`, `TM2119_RADV_BACKUP_DIR`, `TM2119_RADV_STATE_DIR`,
  `TM2119_RADV_PATCHED`, `TM2119_RADV_BACKUP`, `TM2119_RADV_OVERRIDE_FILES`,
  `TM2119_RADV_PROVISION_TMP`.
- Policy/state/desktop integration: `TM2119_POLICY_CONFIG`, `TM2119_STATE_FILE`,
  `TM2119_RUNTIME_STATE`, `TM2119_CONFLICT_STATE`, `TM2119_PPD_STATE_FILE`,
  `TM2119_GPU_DPM_PATHS`, `TM2119_BACKLIGHT_DIR`, `TM2119_USB_SYSFS`,
  `TM2119_XRAY_DROPIN_DIR`, `TM2119_TEST_DIR`, `TM2119_TEST_LOG`.
- `dmem-priority` component sandbox: `DMEM_PRIORITY_ROOT` (fake root prefix) and
  `DMEM_PRIORITY_SYSTEMCTL` (fake `systemctl` path). The tests also set
  `DMEM_TEST_SYSTEMCTL_LOG` for their fake command. Unset both `DMEM_PRIORITY_*`
  variables for real use.
- Optimizulina detection/dmem daemon ad-hoc overrides: `TM2119_OPTIMIZULINA_CONF`
  (shared detection config path), `DMEM_PRIORITY_OPTIMIZULINA` (detector source path),
  `DMEM_PRIORITY_CGROUP_ROOT`, `DMEM_PRIORITY_PROC_ROOT`, `DMEM_PRIORITY_CONF`. The
  unit tests set module globals/temp paths instead; unset these for real use.

## Per-file test map

| Test module | Tests | Coverage |
| --- | --- | --- |
| `tests/test_acpi_events.py` | 1 | Xiaomi WMI notification parsing from ACPI generic-netlink |
| `tests/test_acpi_provision.py` | 17 | DKMS packaging, dependency/header selection, `tm2119-acpi-provision` fast paths/scoped DKMS/direct compile/MOK/signature/missing headers, user-doc ACPI needles |
| `tests/test_activity.py` | 26 | Steam scope/marker detection (native and Flatpak), ignored helpers, unified Optimizulina scanner (launchers, Wine, helper-only and inherited-marker exclusions, fallback metadata, cross-source grace/UID), performance-app matching (`X-Flatpak`, wrappers, empty list), inhibition manager |
| `tests/test_adapters.py` | 11 | PPD and UPower D-Bus adapters: property parsing/writes, holds, `SetActionEnabled`, signals, power-state derivation |
| `tests/test_cli.py` | 9 | CLI `set`/`cycle`/`status`, daemon-first selection, PPD fallback, error propagation |
| `tests/test_config_policy.py` | 30 | `PolicyConfig` defaults/roundtrip/validation/normalization (including `game_disable_fractional_scaling`); `PolicyEngine` profiles, manual precedence/persistence, games, low-battery rules, external holds |
| `tests/test_cu_fix.py` | 32 | `tm2119-cu-fix check`/`fix`/`restore`/`retire-legacy`: fixed hashes, mixed architectures, backups, unknown drivers, failure preservation |
| `tests/test_daemon.py` | 52 | Daemon startup/hotkey, AC game holds, performance apps, master toggle, low-battery, external holds, status snapshot, side-effect integration/recovery; Optimizulina state, real unified-scanner launcher hold/UID inhibition, fullscreen sensor polling budget/idle/async/hung/fallback, PID→scope mapping, multi-monitor gating, bounded layout re-check during fullscreen, manual scale changes while scaling was inactive (integer/multi-monitor sessions), mid-game policy/switch enable, scaling apply/restore/manual override/failure/startup stop, HDR/color-mode preservation across scaling apply/restore |
| `tests/test_daemon_runtime.py` | 6 | GLib/D-Bus runtime wiring, subscriptions, owner-change resubscribe, startup ordering |
| `tests/test_dbus_api.py` | 10 | `org.tm2119.PowerPolicy` methods, validation, polkit authorization, D-Bus object exposure |
| `tests/test_display_scaling.py` | 28 | Shared multi-monitor layout parse/complete emit, `gdctl show -p` property parsing/combine and per-monitor `--color-mode`/`--rgb-range` emission, single-builtin gate, refresh preserves external/non-primary monitors, scaling state machine (apply/restore/latch/manual override/pending/retry/stale/stop, failure-safe override persistence, session-baseline manual changes while inactive, cleanup-recovery status), HDR `bt2100`/RGB-range preservation across scaling apply/restore and user HDR change, combined 60 Hz + scale-1 composition/restore |
| `tests/test_dmem_component.py` | 8 | Sandboxed fake-root/fake-`systemctl` install/uninstall, four-artifact set (including self-contained detector copy)/modes/config preservation, ownership boundary grep, snapshot provenance hashes/mode, `bash -n` |
| `tests/test_dmem_daemon.py` | 9 | Fake-cgroup/proc/config dmem daemon: unified game protection, helper non-protection, clearing on set exit, stale startup reconciliation, other-region preservation, settings reload, `+dmem` chain enablement, detector-load failure safety, UnifiedGameScanner/detector parity with Optimizulina |
| `tests/test_docs.py` | 5 | Config keys/defaults table in `docs/user/configuration.md`, required behavior/commands across README+user+architecture docs, fixed-RADV docs, Optimizulina classification/sensor/scaling/trial and dmem ops docs, status sample in `docs/user/usage.md` |
| `tests/test_docs_links.py` | 2 | Relative link targets resolve across current human docs; README reaches every doc under `docs/` plus `CONTRIBUTING.md`, `AGENTS.md`, `dmem-priority/README.md`, `tools/README.md` |
| `tests/test_fullscreen_sensor.py` | 16 | Extension reply/active-window/wmctrl/xprop parsing, X11 sensor env discovery (desktop-user proc + Xauthority; root env never used), helper failure/timeout, extension command/errors, primary→fallback orchestration, extension/X11 budget split |
| `tests/test_install.py` | 41 | Service wiring, removed Mesa/no-old-flow scans and build/cleanup allowlist, ACPI/EPP/PPD patch checks, install/uninstall script sandboxes, migration wiring, doc scans |
| `tests/test_migration.py` | 16 | Migration helpers, PPD action state persistence, install conflict recording/migration/masking, uninstall restoration/failure preservation (including `gdctl show -p` HDR-preserving display restore) |
| `tests/test_optimizulina.py` | 17 | Canonical detector: Steam per-game/markers/native+Flatpak, launcher scopes, Wine/Proton, ProtonFixes/Steam/DSH/launcher-helper and inherited-marker exclusions, globs/DETECT toggle, settings defaults/overrides/invalid/reload, PID→scope/UID helpers, canonical path |
| `tests/test_policy_components.py` | 3 | Runtime imports/declarations and removal of weak-adapter code/config |
| `tests/test_power_profile.py` | 6 | Firmware profile controller, Fn+K/EC STNM handling and OSD, bounded STNM wait |
| `tests/test_provision_radv.py` | 15 | Fixed-RADV provisioning across Arch/Debian/Nobara, candidate sandbox verification/rejection, already-fixed/unaffected skips, failure preservation, temp-root path independence (`32`/`i686`) |
| `tests/test_side_effects.py` | 32 | Refresh (60 Hz mode apply/restore preserving color mode/RGB range and scale), brightness, USB, xray timer, PPD `amdgpu_dpm` controllers, saved-state restore and failure isolation |
| `tests/test_ui_install.py` | 17 | Extension `ShowProfile`/`ShowWarning`/`GetFocusedWindowState`, prefs keys (including scaling switch row/default/toggle behavior and descriptions, module-scope gettext regression), metadata, no desktop notifications, gjs syntax/prefs behavior, D-Bus/polkit files, install/uninstall wiring, event-driven runtime |

## Adding or changing tests

- Put pure unit tests in `tests/test_<area>.py`; use temporary directories, fake
  runners/commands, and fixture files. Never require root or touch live system paths.
- When a doc moves or its location changes, update the doc test that reads it
  (`test_docs.py`, `test_acpi_provision.py`, `test_install.py`); keep behavior
  needles and config/status assertions, and use whitespace normalization only to
  tolerate rewrapping.
- Add new human docs to the README index so `test_docs_links` passes; relative link
  targets must exist.
- For script changes, add or extend sandboxed tests (for example the fake-root
  `dmem-priority` harness or the `test_install`/`test_acpi_provision` harnesses).
- Update this table and the observed test count/runtime when adding/removing tests.
- Negative check for the link test: temporarily add a broken relative link to a doc,
  run `python3 -m unittest tests.test_docs_links`, confirm it fails, then restore the
  doc and re-run.
