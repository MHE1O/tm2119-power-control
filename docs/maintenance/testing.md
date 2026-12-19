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

**Observed baseline (2026-12-19, worktree, Python 3.14.10):** 310 tests passed;
observed runtime was ~16–26 s across runs (`Ran 310 tests in 25.879s` and
`16.375s`). Before this change the suite was 298 tests (~16–25 s observed). Runtime
varies with machine load; treat ~16–30 s as the current baseline. The suite needs no root and never modifies the
live system, services, cgroups, drivers, or out-of-repo files.

Optional tools affect only conditional tests, which skip with a clear reason when
unavailable:

- `bash` + ELF utilities for the `test_cu_fix` ELF fixture tests;
- `dkms` and `/lib/modules/$(uname -r)/build` for the sandboxed DKMS build test;
- `dbus-python` for the real D-Bus object test in `test_dbus_api`;
- Python `dbus`/`gi` runtime modules for `test_policy_components`;
- `iasl` for the SSDT compilation test in `test_install`;
- `gjs` for the JavaScript syntax/prefs behavior tests in `test_ui_install`.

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

## Per-file test map

| Test module | Tests | Coverage |
| --- | --- | --- |
| `tests/test_acpi_events.py` | 1 | Xiaomi WMI notification parsing from ACPI generic-netlink |
| `tests/test_acpi_provision.py` | 17 | DKMS packaging, dependency/header selection, `tm2119-acpi-provision` fast paths/scoped DKMS/direct compile/MOK/signature/missing headers, user-doc ACPI needles |
| `tests/test_activity.py` | 19 | Steam scope/marker detection (native and Flatpak), ignored helpers, grace tracker, performance-app matching (`X-Flatpak`, wrappers, empty list), inhibition manager |
| `tests/test_adapters.py` | 11 | PPD and UPower D-Bus adapters: property parsing/writes, holds, `SetActionEnabled`, signals, power-state derivation |
| `tests/test_cli.py` | 9 | CLI `set`/`cycle`/`status`, daemon-first selection, PPD fallback, error propagation |
| `tests/test_config_policy.py` | 29 | `PolicyConfig` defaults/roundtrip/validation/normalization; `PolicyEngine` profiles, manual precedence/persistence, games, low-battery rules, external holds |
| `tests/test_cu_fix.py` | 32 | `tm2119-cu-fix check`/`fix`/`restore`/`retire-legacy`: fixed hashes, mixed architectures, backups, unknown drivers, failure preservation |
| `tests/test_daemon.py` | 35 | Daemon startup/hotkey, AC game holds, performance apps, master toggle, low-battery, external holds, status snapshot, side-effect integration/recovery |
| `tests/test_daemon_runtime.py` | 6 | GLib/D-Bus runtime wiring, subscriptions, owner-change resubscribe, startup ordering |
| `tests/test_dbus_api.py` | 10 | `org.tm2119.PowerPolicy` methods, validation, polkit authorization, D-Bus object exposure |
| `tests/test_dmem_component.py` | 8 | Sandboxed fake-root/fake-`systemctl` install/uninstall, artifact set/modes/config preservation, ownership boundary grep, snapshot provenance hashes/mode, `bash -n` |
| `tests/test_docs.py` | 4 | Config keys/defaults table in `docs/user/configuration.md`, required behavior/commands across README+user+architecture docs, fixed-RADV docs, status sample in `docs/user/usage.md` |
| `tests/test_docs_links.py` | 2 | Relative link targets resolve across current human docs; README reaches every doc under `docs/` plus `CONTRIBUTING.md`, `AGENTS.md`, `dmem-priority/README.md`, `tools/README.md` |
| `tests/test_install.py` | 41 | Service wiring, removed Mesa/no-old-flow scans and build/cleanup allowlist, ACPI/EPP/PPD patch checks, install/uninstall script sandboxes, migration wiring, doc scans |
| `tests/test_migration.py` | 16 | Migration helpers, PPD action state persistence, install conflict recording/migration/masking, uninstall restoration/failure preservation |
| `tests/test_policy_components.py` | 3 | Runtime imports/declarations and removal of weak-adapter code/config |
| `tests/test_power_profile.py` | 6 | Firmware profile controller, Fn+K/EC STNM handling and OSD, bounded STNM wait |
| `tests/test_provision_radv.py` | 14 | Fixed-RADV provisioning across Arch/Debian/Nobara, candidate sandbox verification/rejection, already-fixed/unaffected skips, failure preservation |
| `tests/test_side_effects.py` | 32 | Refresh, brightness, USB, xray timer, PPD `amdgpu_dpm` controllers, saved-state restore and failure isolation |
| `tests/test_ui_install.py` | 15 | Extension `ShowProfile`/`ShowWarning`, prefs keys, metadata, no desktop notifications, gjs syntax/prefs behavior, D-Bus/polkit files, install/uninstall wiring, event-driven runtime |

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
