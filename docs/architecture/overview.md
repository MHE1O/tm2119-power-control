# Architecture overview

TM2119 Power Control is a native Linux power-policy stack for the Xiaomi Book Pro
14 2022 (TM2119 / XMCC2119) with a Rembrandt APU. It connects Xiaomi's firmware
profile table to GNOME: Fn+K, GNOME Quick Settings, hardware power limits, CPU
energy-performance preference, Steam/performance-app activity overrides,
Optimizulina game detection (Steam/Flatpak, launchers, Wine/Proton),
performance-app overrides, low-battery rules, managed battery side effects, opt-in
fullscreen fractional-scaling control, and a native GNOME Shell OSD stay synchronized
in both directions. The gaming-purpose layer is classified in
[`optimizulina.md`](optimizulina.md).

> **Model-specific software:** the ACPI methods and profile values apply only to
> TM2119 / XMCC2119.

## Components

| Component | Location | Role |
| --- | --- | --- |
| Power-policy daemon and CLI | `power/tm2119_power/`, `scripts/tm2119-power-profile` | Event-driven policy engine, PPD/UPower/ACPI integration, side effects, D-Bus API, CLI |
| Optimizulina detector | `power/optimizulina.py` | Canonical shared game set, Steam marker/fallback rules, launcher/Wine/Proton detection, PID/UID helpers, shared detection settings |
| OSD extension, top-bar UI, and settings UI | `gnome-extension/xiaomi-power-osd@mhe10/` | Native GNOME Shell OSD (`ShowProfile`, `ShowWarning`), focused-window sensor (`GetFocusedWindowState`), UI capability probe (`GetUiVersion`), top-bar indicator/popup (`indicator.js`, `stylesheet.css`), extension-local placement schema, and `prefs.js` settings UI |
| Installer/uninstaller | `install.sh`, `uninstall.sh`, `scripts/` | Dependency setup, PPD build, fixed RADV provisioning, ACPI/DKMS provisioning, conflict migration, service wiring |
| ACPI sources | `acpi/`, `acpi-call/`, `modules-load/` | Runtime SSDT source and bundled `acpi_call` kernel module source |
| PPD patch | `patches/power-profiles-daemon-tm2119.patch` | TM2119 restrictions and `SetActionEnabled` support for the pinned PPD build |
| `dmem-priority` component | `dmem-priority/` + installed copy of `power/optimizulina.py` | Optional, separately installed root service for game VRAM priority (not managed by root `install.sh`) |
| Dev-only tools | `tools/` | Measurement helper, not installed |
| Documentation | `README.md`, `docs/`, `CONTRIBUTING.md`, `AGENTS.md` | User, architecture, maintenance, and operations docs |
| OpenSpec | `openspec/` | Durable behavior specs (`openspec/specs/`) and change history (`openspec/changes/`) |

Installed payload paths stay at the repository root (`power/`, `scripts/`,
`systemd/`, `acpi/`, `acpi-call/`, `gnome-extension/`, `modules-load/`, `patches/`)
so install/uninstall and tests keep stable paths. Only developer tooling lives
under `tools/`. The full path map is in
[`../maintenance/repo-map.md`](../maintenance/repo-map.md) and
[`install-and-state.md`](install-and-state.md).

## Firmware profile mapping

| Profile | EC STNM | Slow / fast PPT | CPU EPP (AC / battery) |
| --- | --- | --- | --- |
| Eco / Power Saver | `0x02` | 20 W / 35 W | `power` |
| Balanced | `0x01` | 48 W / 60 W | `balance_performance` / `balance_power` |
| Turbo / Performance | `0x03` | 54 W / 65 W | `performance` |

The runtime SSDT wraps the firmware's **HAC1** AC profile table. `\APPL` selects
the EC `STNM` mode and submits the correctly padded `SVRF` / ALIB `0x0C` payload;
after every transition the service verifies **`\DPTC=0`**, preventing the broken
dynamic thermal-query path from reaching the malformed `SVRP` buffer and its
associated errors or unsafe thermal limit. Only `tm2119-power-profile.service`
writes the HAC1/EC path automatically; the CLI `apply` command remains an explicit
root maintenance escape hatch outside automatic policy.

See [`firmware-hotkey-ppd.md`](firmware-hotkey-ppd.md) for the firmware, hotkey, and
PPD synchronization mechanics.

## Python module map

- `power/tm2119_power/__init__.py`: profile names, STNM/profile mapping, cycle order.
- `config.py`: policy defaults, file parsing/validation, atomic persistence.
- `policy.py`: pure `PolicyEngine` state machine for power source, manual
  selections, AC-only activity overrides, low-battery rules, external holds, and the
  master toggle.
- `adapters.py`: fakeable PPD and UPower D-Bus clients (property writes via
  `org.freedesktop.DBus.Properties.Set`, holds, `SetActionEnabled`, signal parsing,
  power-state derivation).
- `optimizulina.py` (repository root `power/`, installed next to the package):
  canonical shared Optimizulina game detection, helper/ignore lists, PID-to-scope/UID
  helpers, and shared `/etc/dmem-priority.conf` detection-settings reload.
- `activity.py`: unified game scanner combining Steam marker/fallback extraction and
  the shared detector under one grace tracker, plus performance-app detection.
- `inhibit.py`: logind idle and GNOME SessionManager idle/screensaver inhibition.
- `side_effects.py`: refresh, brightness, USB, xray timer, PPD action, and
  fullscreen-scaling coordination with saved-state restoration.
- `display_layout.py`: shared `gdctl show -p` layout parser (including per-monitor
  `color-mode`/`rgb-range` properties) and complete non-persistent `gdctl set` writer
  preserving every logical monitor/connector and HDR/color settings.
- `display_scaling.py`: `FullscreenScalingController` (single-built-in-monitor
  gating, scale 1 apply, exact restore, latches, manual override, pending retry).
- `fullscreen_sensor.py`: extension `GetFocusedWindowState` primary sensor, X11/EWMH
  fallback with desktop-user environment discovery, short timeouts, and fallback.
- `daemon.py` / `daemon_runtime.py`: event-driven orchestration, coalesced idle
  reconciliation, ACPI netlink and 50 ms hotkey waits, SIGTERM/SIGINT cleanup, GLib
  main loop.
- `dbus_api.py`: `org.tm2119.PowerPolicy` service with validation and polkit
  authorization.
- `migration.py`: installer/uninstaller conflict migration and restoration helper.
- `desktop.py`: desktop-user/session discovery and demotion helpers for running
  desktop commands.
- `state.py`: atomic JSON stores for the status snapshot and saved runtime/conflict
  state.
- `status.py`: formatting for `tm2119-power-profile status`.
- `system.py` / `cli.py`: hardware/ACPI/OSD backend and CLI/systemd entry point.
- `acpi_events.py`: minimal ACPI generic-netlink listener for Xiaomi WMI
  notifications.

## Shell and system files

- `scripts/common.sh`: shared distro, desktop-user, package
  ownership/build-identity/integrity, DKMS, and `acpi_call` provider helpers
  (sourced, not executed; installed at `/usr/local/lib/tm2119-power/common.sh` for
  `tm2119-cu-fix`).
- `scripts/build-install-power-profiles-daemon.sh`: clones/builds the pinned
  `power-profiles-daemon` source and installs `/usr/local/libexec/power-profiles-daemon-tm2119`.
- `scripts/provision-fixed-radv.sh`: detects Rembrandt RADV state, sandbox-verifies
  fixed distribution candidates, provisions packages per architecture, and records
  per-path hashes.
- `scripts/tm2119-cu-fix.sh`: installed as `/usr/local/bin/tm2119-cu-fix`; per-path
  check/fix/restore/retire-legacy helper using live-probe, recorded-hash, and
  package-sibling evidence, with atomic fixed-manifest refresh in `fix`.
- `scripts/tm2119-acpi-provision.sh`: installed as
  `/usr/local/bin/tm2119-acpi-provision`; service-start `acpi_call` recovery.
- `scripts/tm2119-power-profile`: installed CLI wrapper that sets `PYTHONPATH` and
  `TM2119_AML` and invokes `python3 -m tm2119_power`.
- `scripts/install-power-osd.sh`: stages the extension in a temporary sibling
  directory as the desktop user, compiles its GSettings schema with
  `glib-compile-schemas`, swaps it into place only on success while preserving the
  previous extension on failure, enables it, and probes `GetFocusedWindowState` and
  `GetUiVersion` to warn when a logout/login is needed. `install.sh` treats its
  failure as non-fatal so the policy service still restarts.
- `gnome-extension/xiaomi-power-osd@mhe10/`: `extension.js` owns the session
  D-Bus OSD/sensor object (`ShowProfile`, `ShowWarning`, `GetFocusedWindowState`,
  `GetUiVersion`); `indicator.js` owns the top-bar panel button, compact popup,
  placement handling, and 2-second async `org.tm2119.PowerPolicy` status/policy
  polling; `stylesheet.css` holds scoped `tm2119-power-*` styles; `schemas/`
  defines the extension-local GSettings schema for `panel-box`/`panel-position`;
  `prefs.js` contains the full policy and Appearance settings UI.
- `systemd/tm2119-power-profile.service`: service unit with `ExecStartPre` helpers;
  ordered after and wanting `power-profiles-daemon.service`, pulled by
  `graphical.target`.
- `systemd/power-profiles-daemon.tm2119.conf`: PPD drop-in
  (`90-tm2119-boost.conf` installed).
- `systemd/org.tm2119.PowerPolicy.conf`, `org.tm2119.power-policy.policy`, and
  `50-tm2119-power-policy.rules.in`: D-Bus policy, polkit action, and
  desktop-user-scoped rule template.

## Event flow

1. The daemon runs a GLib main loop with Python D-Bus bindings and subscribes to
   PPD `PropertiesChanged` (`ActiveProfile`, `ActiveProfileHolds`, `ActionsInfo`),
   PPD `NameOwnerChanged`, UPower line-power and battery properties, and the ACPI
   generic-netlink multicast group (Xiaomi WMI event `0x16`).
2. Events are coalesced through a single GLib idle reconciliation that suppresses
   duplicate self-originated notifications and computes the next policy state in
   `PolicyEngine`.
3. The daemon writes GNOME/PPD (`ActiveProfile` or holds), applies the EC/HAC1
   hardware path, updates managed side effects (including fullscreen scaling when
   conditions hold), writes the status snapshot, and emits an OSD message through the
   extension when the visible state changes.
4. While an Optimizulina game is active and automatic policy is on, an isolated
   bounded poll (0.5–1 s target, ≤ 1 s timeout, no overlap) reads the fullscreen
   sensor; with the scaling switch enabled, a bounded layout re-check (default 2 s)
   re-evaluates display scaling while the game remains fullscreen. Unchanged state
   does not spawn display writes, and sensor loss restores any applied scale. Idle
   paths spawn no polling helper.
5. On `SIGTERM`/`SIGINT`, it releases own PPD holds and inhibitions and restores
   managed side effects (including fullscreen scaling) before exit. If D-Bus/GLib or a
   listener is unavailable, it logs the failure and falls back to a low-frequency poll
   so the service still starts and applies policy.

Detailed signal, hotkey, and PPD mechanics are in
[`firmware-hotkey-ppd.md`](firmware-hotkey-ppd.md). The RADV flow is in
[`radv-cu-fix.md`](radv-cu-fix.md). Installation paths and state are in
[`install-and-state.md`](install-and-state.md).

## Native OSD, top-bar UI, and settings

The `xiaomi-power-osd@mhe10` extension exports
`org.tm2119.PowerProfile.ShowProfile(profile, source)`,
`ShowWarning(title, body)`, `GetFocusedWindowState` returning
`(fullscreen, pid, wm_class)`, and `GetUiVersion` returning `"2"` on the GNOME
Shell session bus. It uses `osdWindowManager.showOne()` on newer Shell releases
and `osdWindowManager.show()` on GNOME 45–48. `extension.js` exports the D-Bus
object before starting `indicator.js` and isolates top-bar/settings startup
failures so OSD, sensor, and `GetUiVersion` methods stay available even if the
schema or indicator cannot initialize.

`indicator.js` adds a `PanelMenu.Button` whose symbolic icon tracks the effective
profile (`power-saver`, `balanced`, `performance`), with neutral/unknown and
warning/unavailable fallbacks. Its compact popup contains a status
`PopupSubMenuMenuItem` updated in place, three profile pills calling
`SelectProfile`, `PopupSwitchMenuItem` rows for `automatic_policy` and
`game_disable_fractional_scaling` sending partial `SetPolicy` updates, and Refresh
and All settings actions. Reads and writes use asynchronous
`org.tm2119.PowerPolicy` system D-Bus calls with a 2-second poll, in-flight guard,
cancellation, pending-mutation shielding, and inline error reporting. The module
never performs display writes or desktop notifications. Placement comes from the
extension-local GSettings schema `org.gnome.shell.extensions.xiaomi-power-osd`
(`panel-box`, `panel-position`), edited under Appearance in `prefs.js`; changes
rebuild the panel button after the close delay while keeping the schema values in
the user's dconf.

`prefs.js` talks only to the daemon's system D-Bus API plus the extension-local
placement schema; it never writes root-owned files directly.

## Capability-to-spec map

| Capability spec | Covers | Primary implementation/files |
| --- | --- | --- |
| `openspec/specs/activity-power-policy/spec.md` | Power-source selection, manual precedence/persistence, game and performance-app activity, low-battery rules, PPD holds, inhibition, managed side effects, settings UI, status, event sync | `policy.py`, `daemon.py`, `daemon_runtime.py`, `activity.py`, `inhibit.py`, `side_effects.py`, `adapters.py`, `dbus_api.py`, `config.py`, extension |
| `openspec/specs/optimizulina/spec.md` | Unified game set/state, fullscreen sensor, scaling control, shared dmem detection | `optimizulina.py`, `activity.py`, `fullscreen_sensor.py`, `display_layout.py`, `display_scaling.py`, `daemon.py`, `dmem-priority/`, extension |
| `openspec/specs/power-policy-installation/spec.md` | Install/migration/uninstall, conflict restoration, extension bridge, extension schema staging/compilation and failure preservation, ACPI/DKMS provisioning, fixed-RADV provisioning and retirement | `install.sh`, `uninstall.sh`, `scripts/common.sh`, `scripts/install-power-osd.sh`, `scripts/provision-fixed-radv.sh`, `migration.py`, `systemd/` |
| `openspec/specs/power-policy-ui/spec.md` | Top-bar effective-profile indicator, popup status header/details, profile pills and policy switches, pending/error behavior, placement settings, `GetUiVersion` advertisement, D-Bus authorization, scaling/HDR boundary | `gnome-extension/xiaomi-power-osd@mhe10/{extension.js,indicator.js,stylesheet.css,prefs.js,metadata.json,schemas/*}` |
| `openspec/specs/power-profile-sync/spec.md` | Fn+K/EC STNM synchronization and OSD behavior | `system.py`, `cli.py`, `acpi_events.py`, `daemon.py` |
| `openspec/specs/radv-cu-fix/spec.md` | `tm2119-cu-fix` check/fix/restore, per-path hash verification, legacy retirement | `scripts/tm2119-cu-fix.sh`, `scripts/provision-fixed-radv.sh` |

The `dmem-priority` component is adopted from a separate root setup and has its own
documentation in [`../operations/dmem-game-vram-priority.md`](../operations/dmem-game-vram-priority.md).
