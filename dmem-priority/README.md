# dmem-priority component

`dmem-priority` is the in-repo copy of the TM2119 **game VRAM priority** root service.
It enables the kernel `dmem` device-memory cgroup controller across the user cgroup
chain and sets `dmem.min`/`dmem.low` = `PROTECT_MIB` (default 1.5 GiB) on detected game
scopes so amdgpu TTM eviction prefers other cgroups' VRAM when the 2 GiB UMA is under
pressure.

- Full design, detection rules, management, and rollback:
  [`../docs/operations/dmem-game-vram-priority.md`](../docs/operations/dmem-game-vram-priority.md).
- Dated live state/hashes for both components:
  [`../docs/operations/laptop-state.md`](../docs/operations/laptop-state.md).
- Deployment/rollback safety:
  [`../docs/maintenance/rollout-and-rollback.md`](../docs/maintenance/rollout-and-rollback.md).

## Files

| File | Installed path | Mode |
| --- | --- | --- |
| `dmem-priority` | `/usr/local/sbin/dmem-priority` | 0755 |
| `dmem-priority.service` | `/etc/systemd/system/dmem-priority.service` | 0644 |
| `dmem-priority.conf` | `/etc/dmem-priority.conf` (only if absent) | 0644 |
| `install.sh` | not installed | optional, separate installer |
| `uninstall.sh` | not installed | optional, separate uninstaller |

## Ownership boundary

- The root TM2119 power-control `install.sh` and `uninstall.sh` are power-control-only
  and **never** invoke, copy, or reference `dmem-priority/`; the same is true for
  `scripts/*`.
- `dmem-priority/install.sh` and `dmem-priority/uninstall.sh` manage only the three
  artifacts above. They never touch power-control files, cgroups directly, or the
  out-of-repo archive.
- Overall `dmem` accounting is reset only by a reboot: VRAM allocated before `dmem`
  was enabled stays charged to the root cgroup until apps restart or the machine
  reboots, and the controller chain persists until reboot. The service re-enables the
  chain at boot. Neither script reboots anything, and running either script against
  the live system requires explicit user consent.

## Provenance (snapshot 2026-12-19, Europe/Moscow)

These files are a byte-for-byte snapshot of the live deployment, captured read-only
on 2026-12-19; the live files were not modified. Verified with `sha256sum` and `cmp`
equality, with daemon mode 0755 and unit/config mode 0644.

| Source path | Repo file | SHA-256 |
| --- | --- | --- |
| `/usr/local/sbin/dmem-priority` | `dmem-priority/dmem-priority` | `287a9479aaf2cc8d1ddbb679cbde09066770765e9077c2a62ed073e4862cc3ec` |
| `/etc/systemd/system/dmem-priority.service` | `dmem-priority/dmem-priority.service` | `25953b026dd5dcd8fbc585b98e195ccab8995dd9061653e618a148f878a494b1` |
| `/etc/dmem-priority.conf` | `dmem-priority/dmem-priority.conf` | `01e766ead6ba57455b701db9fc4eea2c2420e15233f39993740d8d2ae8a467a4` |

The repo copy is the maintained source for future changes. Redeploying it to the live
system is a separate, explicitly consented action; do not run the installers during
documentation/CI work.

## Install / update / remove (optional, separate from power-control)

```sh
sudo ./dmem-priority/install.sh     # deploy component files, preserve existing config
sudo ./dmem-priority/uninstall.sh   # disable/stop and remove the three files
```

`install.sh` copies the daemon/unit with fixed modes, installs the default config
only when `/etc/dmem-priority.conf` is absent (preserving local settings), runs
`systemctl daemon-reload`, enables and restarts `dmem-priority.service`, and prints
the reboot caveat. `uninstall.sh` disables/stops the service, removes the three
artifacts, reloads systemd, and prints the reboot caveat. Neither script is called by
the root power-control installers.

## Verification

- `bash -n dmem-priority/install.sh dmem-priority/uninstall.sh`.
- `tests/test_dmem_component.py` runs the scripts in a temporary fake-root with a
  fake `systemctl` through the test-only environment overrides
  `DMEM_PRIORITY_ROOT` and `DMEM_PRIORITY_SYSTEMCTL` (unset for real use). It checks
  fixed modes, config preservation, only the three artifact paths, daemon-reload and
  enable/restart/disable/stop calls, no power-control file references, and that root
  `install.sh`/`uninstall.sh`/`scripts/*` never reference `dmem`.
- Static ownership check: `grep -n 'dmem' install.sh uninstall.sh scripts/*` returns
  no matches.
- This change did not execute the scripts against the live system; live deployment
  is a separate user-approved action documented in
  [`../docs/maintenance/rollout-and-rollback.md`](../docs/maintenance/rollout-and-rollback.md).
