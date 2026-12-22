# TM2119 Power Control

Native Linux power-policy control for the **Xiaomi Book Pro 14 2022 (TM2119 /
XMCC2119)** with a Ryzen 6000 Rembrandt APU.

It connects Xiaomi's firmware profile table to GNOME: **Fn+K**, GNOME Quick
Settings, hardware power limits, CPU energy-performance preference,
Optimizulina game detection (Steam/Flatpak, launchers, and Wine/Proton),
performance-app overrides, low-battery rules, managed battery side effects, opt-in
fullscreen fractional-scaling control, and a native GNOME Shell OSD stay synchronized
in both directions.

> **Model-specific software:** use only on TM2119 / XMCC2119. The ACPI methods and
> profile values are not generic Xiaomi laptop controls.

## What it provides

- **Eco / Power Saver:** 20 W slow PPT, 35 W fast PPT, `power` EPP.
- **Balanced:** 48 W slow PPT, 60 W fast PPT, `balance_performance` EPP (`balance_power`
  on battery).
- **Turbo / Performance:** 54 W slow PPT, 65 W fast PPT, `performance` EPP.
- One automatic power-policy owner: default AC `balanced`, battery `power-saver`,
  manual selection precedence, optional remembered manual profiles, one Optimizulina
  game set for Steam/Flatpak, launcher, and Wine/Proton games plus separate
  performance-app overrides with AC-only PPD `performance` holds, and configurable
  low-battery `power-saver` rule (default 20%).
- Managed battery side effects (opt-in refresh 60 Hz and brightness cap, USB
  autosuspend whitelist, `xray-failover.timer` drop-in, opt-in PPD `amdgpu_dpm`, and
  opt-in fullscreen fractional scaling to 1), OSD-only notifications, a top-bar
  power indicator with compact profile/policy controls, extension settings UI, and a
  validated D-Bus API.
- One canonical Optimizulina game set shared with the optional `dmem-priority` VRAM
  protection service (self-contained detector copy; shared detection settings in
  `/etc/dmem-priority.conf`).
- Event-driven synchronization through PPD/UPower signals and ACPI generic-netlink;
  automatic dependencies, patched PPD build, DKMS `acpi_call`, fixed-distribution RADV
  provisioning, conflict migration, CLI, and OSD extension installation on Arch Linux,
  Fedora / Nobara, and Ubuntu / Debian.

## Components

| Component | Location | Start here |
| --- | --- | --- |
| Power-policy daemon, CLI, side effects, migration | `power/tm2119_power/`, `scripts/`, `systemd/` | [`docs/user/usage.md`](docs/user/usage.md), [`docs/architecture/overview.md`](docs/architecture/overview.md) |
| OSD, top-bar UI, and settings UI | `gnome-extension/xiaomi-power-osd@mhe10/` | [`docs/user/configuration.md`](docs/user/configuration.md), [`docs/user/usage.md`](docs/user/usage.md), [`docs/architecture/overview.md`](docs/architecture/overview.md) |
| Installer, update, and uninstaller | `install.sh`, `uninstall.sh`, `scripts/`, `acpi/`, `acpi-call/`, `patches/` | [`docs/user/installation.md`](docs/user/installation.md), [`docs/architecture/install-and-state.md`](docs/architecture/install-and-state.md) |
| `dmem-priority` (optional, separate root component) | `dmem-priority/` + shared `power/optimizulina.py` copy | [`dmem-priority/README.md`](dmem-priority/README.md), [`docs/operations/dmem-game-vram-priority.md`](docs/operations/dmem-game-vram-priority.md) |
| Optimizulina gaming layer | `power/optimizulina.py`, `power/tm2119_power/`, `gnome-extension/`, `dmem-priority/` | [`docs/architecture/optimizulina.md`](docs/architecture/optimizulina.md) |
| Developer measurement tool | `tools/` | [`tools/README.md`](tools/README.md) |
| Docs and OpenSpec change history | `docs/`, `openspec/` | [`CONTRIBUTING.md`](CONTRIBUTING.md), [`docs/maintenance/openspec.md`](docs/maintenance/openspec.md) |

## Quick start

Run from a logged-in GNOME desktop session. The installer requests root privileges
with `sudo` when necessary. Arch Linux, Fedora / Nobara, and Ubuntu / Debian are
supported; an internet connection is required for package installation, the pinned
PPD source build, and fixed RADV package downloads when an installed driver is not
already upstream-fixed.

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git && cd tm2119-power-control && ./install.sh
```

See [`docs/user/installation.md`](docs/user/installation.md) for what the installer
does, Secure Boot/MOK enrollment, kernel and Mesa update guidance, conflict
migration, and recovery.

### Use

Use **Fn+K**, GNOME Quick Settings, the extension settings UI, the top-bar
power indicator popup, or:

```sh
tm2119-power-profile status
tm2119-power-profile set power-saver
tm2119-power-profile set balanced
tm2119-power-profile set performance
tm2119-power-profile cycle
tm2119-power-profile osd balanced
```

Check service health with:

```sh
systemctl status tm2119-power-profile.service
journalctl -u tm2119-power-profile.service
```

Behavior, configuration keys, side effects, and the status sample are documented in
[`docs/user/usage.md`](docs/user/usage.md) and
[`docs/user/configuration.md`](docs/user/configuration.md).

### Uninstall

```sh
cd tm2119-power-control && ./uninstall.sh
```

The uninstaller restores recorded conflict states and managed side effects, removes
the utility's service, helpers, DKMS registration, policy/state, D-Bus/polkit
integration, and OSD extension, and leaves fixed distribution RADV drivers installed
and untouched. Failures preserve recovery state for retry; see
[`docs/user/installation.md`](docs/user/installation.md) and
[`docs/maintenance/rollout-and-rollback.md`](docs/maintenance/rollout-and-rollback.md).

The optional `dmem-priority` game-VRAM component is **not** installed by `./install.sh`
and has its own scripts and consent requirements; see
[`dmem-priority/README.md`](dmem-priority/README.md).

## Documentation index

| Area | Docs |
| --- | --- |
| User guide | [`installation.md`](docs/user/installation.md) · [`configuration.md`](docs/user/configuration.md) · [`usage.md`](docs/user/usage.md) · [`troubleshooting.md`](docs/user/troubleshooting.md) |
| Architecture | [`overview.md`](docs/architecture/overview.md) · [`optimizulina.md`](docs/architecture/optimizulina.md) · [`firmware-hotkey-ppd.md`](docs/architecture/firmware-hotkey-ppd.md) · [`radv-cu-fix.md`](docs/architecture/radv-cu-fix.md) · [`install-and-state.md`](docs/architecture/install-and-state.md) |
| Maintenance | [`repo-map.md`](docs/maintenance/repo-map.md) · [`testing.md`](docs/maintenance/testing.md) · [`changing-the-project.md`](docs/maintenance/changing-the-project.md) · [`documentation.md`](docs/maintenance/documentation.md) · [`openspec.md`](docs/maintenance/openspec.md) · [`build-and-cleanup.md`](docs/maintenance/build-and-cleanup.md) · [`rollout-and-rollback.md`](docs/maintenance/rollout-and-rollback.md) |
| Operations | [`laptop-state.md`](docs/operations/laptop-state.md) · [`dmem-game-vram-priority.md`](docs/operations/dmem-game-vram-priority.md) |
| Contributing / agents | [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`AGENTS.md`](AGENTS.md) |
| Components and tools | [`dmem-priority/README.md`](dmem-priority/README.md) · [`tools/README.md`](tools/README.md) |

## License

GPL-3.0-or-later. The bundled `acpi_call` source retains its original copyright and
license; see `acpi-call/acpi_call.c` and [`LICENSE`](LICENSE).
