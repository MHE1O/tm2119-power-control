# Laptop state snapshot (2026-12-19)

Read-only inspection of the live TM2119 laptop on **2026-12-19 between 16:25 and
16:29 Europe/Moscow**, after the `organize-project-structure` work was captured.
This document records what was observed; the inspection did not modify services,
cgroups, drivers, or installed files.

Related docs:
[`dmem-game-vram-priority.md`](dmem-game-vram-priority.md) (full dmem design and
management), [`../../dmem-priority/README.md`](../../dmem-priority/README.md)
(component provenance and optional scripts),
[`../architecture/install-and-state.md`](../architecture/install-and-state.md)
(installed paths and state files), and
[`../maintenance/rollout-and-rollback.md`](../maintenance/rollout-and-rollback.md)
(deployment and rollback).

## Services and current policy

| Service | `is-enabled` | `is-active` |
| --- | --- | --- |
| `tm2119-power-profile.service` | `enabled` | `active` |
| `power-profiles-daemon.service` | `enabled` | `active` |
| `dmem-priority.service` | `enabled` | `active` |

- `org.tm2119.PowerPolicy` on the system bus was owned by the root daemon
  (`busctl --system status org.tm2119.PowerPolicy`: PID 1754, UID 0).
- `powerprofilesctl get` returned `power-saver`.
- Snapshot `/run/tm2119-power/state.json` (daemon running): power source `battery`,
  battery 88% discharging, automatic policy enabled, base and effective profile
  `power-saver` (`automatic-battery`), low-battery override inactive, no game or
  performance app active, no PPD holds, refresh/brightness off, USB autosuspend
  active for `8-1.1` (`046d:c52f`) and `9-1.3` (`05e3:0749`), xray timer active at 30 s
  with drop-in `/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf`,
  `amdgpu_dpm` supported and disabled.

## Power-control component

Installed by `./install.sh` (file timestamps 2026-12-17 12:20–12:21); no install or
uninstall was run during this snapshot. Observed installed paths:

| Path | Observed |
| --- | --- |
| `/etc/systemd/system/tm2119-power-profile.service` | 830 bytes, root-owned `0644` |
| `/usr/local/bin/tm2119-power-profile` | 353 bytes, root-owned `0755` |
| `/usr/local/bin/tm2119-acpi-provision` | 5588 bytes, root-owned `0755` |
| `/usr/local/bin/tm2119-cu-fix` | 18683 bytes, root-owned `0755` |
| `/usr/local/libexec/power-profiles-daemon-tm2119` | 471104 bytes, root-owned `0755` |
| `/usr/local/lib/tm2119-power/tm2119_power/` | installed Python package (directory) |
| `/usr/local/share/tm2119/tm2119-runtime.aml` | installed SSDT |
| `/etc/tm2119-power/policy.conf` | 662 bytes, default policy values |
| `/etc/tm2119-power/desktop-user` | 6 bytes, recorded desktop username |
| `/var/lib/tm2119-power/` | state dir: `acpi-call-modules` (183 bytes), `conflict-state.json` (403 bytes), `fixed-radv.manifest` (190 bytes), `runtime-state.json` (383 bytes) |
| `/run/tm2119-power/state.json` | live policy snapshot (3547 bytes at 16:29) |
| `/lib/modules/7.3.8-201.nobara.fc44.x86_64/extra/acpi_call.ko.zst` | module returned by `modinfo -n acpi_call` |
| `~/.local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10/` | `extension.js`, `metadata.json`, `prefs.js` |

`fixed-radv.manifest` recorded two verified fixed driver paths
(`/usr/lib64/libvulkan_radeon.so`, `/usr/lib/libvulkan_radeon.so`).
`conflict-state.json` held recorded original states for `falcond`,
`auto_power_profile`, `gsd_low_battery`, and `amdgpu_dpm`.

SHA-256 hashes of installed power-control files observed at snapshot time:

| File | SHA-256 |
| --- | --- |
| `/etc/systemd/system/tm2119-power-profile.service` | `07e1bd39605a837142228d97e042033cc14a47b7b1f9e563bae4e02095227060` |
| `/usr/local/bin/tm2119-power-profile` | `403c21d2d13a8c5f4e32feda7e6e86c7818d5a526a63cc12a86f4f77281d768f` |
| `/usr/local/bin/tm2119-acpi-provision` | `d09e430f0f41d5052afa821059723ccd25c6b221a3e76a9d3f668bde4020c595` |
| `/usr/local/bin/tm2119-cu-fix` | `d9a87241a5cc4ae6e5699f1a53af6577596ad9bd59de045d4ad3f343a4d451ba` |
| `/usr/local/libexec/power-profiles-daemon-tm2119` | `5b87303e803a448218dcf6c52bfae56dfc284bedc9f0579330e392f3ae60b8a8` |

## dmem-priority component

The live root service files were snapshotted byte-for-byte into `dmem-priority/` on
2026-12-19 (read-only source). Source and repo copy hashes matched, and the live
files still matched the baseline recorded before the repository work started; the
live files were not modified.

| Source path | Repo file | Mode | SHA-256 |
| --- | --- | --- | --- |
| `/usr/local/sbin/dmem-priority` | `dmem-priority/dmem-priority` | 0755 | `287a9479aaf2cc8d1ddbb679cbde09066770765e9077c2a62ed073e4862cc3ec` |
| `/etc/systemd/system/dmem-priority.service` | `dmem-priority/dmem-priority.service` | 0644 | `25953b026dd5dcd8fbc585b98e195ccab8995dd9061653e618a148f878a494b1` |
| `/etc/dmem-priority.conf` | `dmem-priority/dmem-priority.conf` | 0644 | `01e766ead6ba57455b701db9fc4eea2c2420e15233f39993740d8d2ae8a467a4` |

The config content is the default `PROTECT_MIB=1536`, `DETECT_WINE_PROTON=1`, empty
`EXTRA_GAME_GLOBS=`. The service state was unchanged before and after the snapshot:
`enabled` and `active`.

The table above records the live 2026-12-19 snapshot. The maintained repository copy
was later updated by `optimizulina-fullscreen-scaling` to use the shared Optimizulina
detector (`/usr/local/lib/dmem-priority/optimizulina.py`), clear protection when a
scope leaves the game set, and reconcile stale startup protection; those live files
were **not** changed and still match the hashes above. The repository hashes and the
redeploy/rollback note are in [`../../dmem-priority/README.md`](../../dmem-priority/README.md).

## Read-only health checks

The commands below only read service state, files, and snapshots; none applies
policy, restarts services, or modifies files:

```sh
systemctl is-enabled tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service
systemctl is-active  tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service
systemctl status tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service --no-pager
busctl --system status org.tm2119.PowerPolicy
powerprofilesctl get
sudo tm2119-power-profile status
journalctl -u tm2119-power-profile.service -b --no-pager
journalctl -u dmem-priority -n 30 --no-pager
sha256sum /usr/local/sbin/dmem-priority /etc/systemd/system/dmem-priority.service /etc/dmem-priority.conf
sha256sum dmem-priority/dmem-priority dmem-priority/dmem-priority.service dmem-priority/dmem-priority.conf
modinfo -n acpi_call
```

`tm2119-power-profile status` is read-only but its installed wrapper uses `sudo` for
non-root callers, so run it interactively or read `/run/tm2119-power/state.json`
directly. Do not reboot, disable services, or modify cgroups/drivers without the
user's consent; live redeployment of `dmem-priority` or power-control is a separate,
explicitly approved action.
