# dmem-priority component

`dmem-priority` is the in-repo copy of the TM2119 **game VRAM priority** root service.
It enables the kernel `dmem` device-memory cgroup controller across the user cgroup
chain and sets `dmem.min`/`dmem.low` = `PROTECT_MIB` (default 1.5 GiB) on scopes in
the shared **Optimizulina game set** so amdgpu TTM eviction prefers other cgroups'
VRAM when the 2 GiB UMA is under pressure. Protection is cleared from scopes that
leave the game set and stale game protection for its VRAM region is reconciled at
startup.

- Full design, detection rules, management, and rollback:
  [`../docs/operations/dmem-game-vram-priority.md`](../docs/operations/dmem-game-vram-priority.md).
- Optimizulina classification, unified game set, and shared settings/reload:
  [`../docs/architecture/optimizulina.md`](../docs/architecture/optimizulina.md).
- Dated live state/hashes for both components:
  [`../docs/operations/laptop-state.md`](../docs/operations/laptop-state.md).
- Deployment/rollback safety:
  [`../docs/maintenance/rollout-and-rollback.md`](../docs/maintenance/rollout-and-rollback.md).

## Files

| File | Installed path | Mode |
| --- | --- | --- |
| `dmem-priority` | `/usr/local/sbin/dmem-priority` | 0755 |
| `../power/optimizulina.py` (self-contained copy) | `/usr/local/lib/dmem-priority/optimizulina.py` | 0644 |
| `dmem-priority.service` | `/etc/systemd/system/dmem-priority.service` | 0644 |
| `dmem-priority.conf` | `/etc/dmem-priority.conf` (only if absent) | 0644 |
| `install.sh` | not installed | optional, separate installer |
| `uninstall.sh` | not installed | optional, separate uninstaller |

The daemon loads `/usr/local/lib/dmem-priority/optimizulina.py` explicitly by file
path (no `sys.path`/package import) and uses the shared detector copy for game
detection, helper exclusions, and PID/scope rules. That copy is independent of
`/usr/local/lib/tm2119-power`: root power-control uninstall cannot break dmem, and
dmem needs no runtime dependency on the power package. dmem scans the configured
desktop-user app slice (user-1000 on this laptop; power discovery can cover other
user slices, but the shared rules are identical).

## Ownership boundary

- The root TM2119 power-control `install.sh` and `uninstall.sh` are power-control-only
  and **never** invoke, copy, or reference `dmem-priority/`; the same is true for
  `scripts/*`. Root `install.sh` installs its own copy of `optimizulina.py` under
  `/usr/local/lib/tm2119-power/`.
- `dmem-priority/install.sh` and `dmem-priority/uninstall.sh` manage only the four
  artifacts above (including the self-contained detector copy). They never touch
  power-control runtime files, cgroups directly, or the out-of-repo archive.
- Overall `dmem` accounting is reset only by a reboot: VRAM allocated before `dmem`
  was enabled stays charged to the root cgroup until apps restart or the machine
  reboots, and the controller chain persists until reboot. The service re-enables the
  chain at boot. Neither script reboots anything, and running either script against
  the live system requires explicit user consent.

## Detection settings and reload

`EXTRA_GAME_GLOBS` and `DETECT_WINE_PROTON` are shared Optimizulina detection settings
read from `/etc/dmem-priority.conf` by both `dmem-priority` and the TM2119 power
daemon, and both reload them when the file changes so they cannot diverge.
`PROTECT_MIB` is dmem-only. Steam client/helper, Proton/ProtonFixes, launcher-helper,
and DSH scopes are never protected, and stale protection for the configured VRAM
region is cleared at startup or when a scope leaves the game set.

## Provenance

### Deployment history

#### 2026-12-18 install / 2026-12-19 capture (superseded)

The original live files were captured read-only on 2026-12-19 into `dmem-priority/`;
that baseline is retained here for history. It was replaced on 2026-12-20 (below).

| Source path | Repo file | SHA-256 |
| --- | --- | --- |
| `/usr/local/sbin/dmem-priority` | old live snapshot | `287a9479aaf2cc8d1ddbb679cbde09066770765e9077c2a62ed073e4862cc3ec` |
| `/etc/systemd/system/dmem-priority.service` | `dmem-priority/dmem-priority.service` | `25953b026dd5dcd8fbc585b98e195ccab8995dd9061653e618a148f878a494b1` |
| `/etc/dmem-priority.conf` | `dmem-priority/dmem-priority.conf` | `01e766ead6ba57455b701db9fc4eea2c2420e15233f39993740d8d2ae8a467a4` |

#### 2026-12-20 redeploy (current)

`sudo ./dmem-priority/install.sh` was run with explicit user approval on 2026-12-20.
It preserved `/etc/dmem-priority.conf`, installed the updated daemon and the
self-contained detector copy `/usr/local/lib/dmem-priority/optimizulina.py`, and
restarted the service. The laptop rebooted at 01:26; the unit is enabled/active and
re-enabled the dmem controller chain at boot. Current live hashes:

| Source path | Repo file | SHA-256 |
| --- | --- | --- |
| `/usr/local/sbin/dmem-priority` | `dmem-priority/dmem-priority` | `030b86225224f63ebadbf573f7acdee91e57ddc01b4d5b9786481a7342c18ae7` |
| `/usr/local/lib/dmem-priority/optimizulina.py` | `../power/optimizulina.py` | `d7867bbc470e63fdef3a7d3e47aad795f0ebc2fd5a9dd6f8347c16cc61f5a0ed` |
| `/etc/systemd/system/dmem-priority.service` | `dmem-priority/dmem-priority.service` | `25953b026dd5dcd8fbc585b98e195ccab8995dd9061653e618a148f878a494b1` |
| `/etc/dmem-priority.conf` | preserved local config | `01e766ead6ba57455b701db9fc4eea2c2420e15233f39993740d8d2ae8a467a4` |

### Maintained repository files (Optimizulina shared detector)

The repository copy was updated by `optimizulina-fullscreen-scaling` to use the
shared detector, clear protection from scopes leaving the game set, reconcile stale
startup protection, and document the shared detection settings. It has been the
live deployment since 2026-12-20; see `docs/operations/laptop-state.md` for the
current verified snapshot.

| Repo file | SHA-256 |
| --- | --- |
| `dmem-priority/dmem-priority` | `030b86225224f63ebadbf573f7acdee91e57ddc01b4d5b9786481a7342c18ae7` |
| `dmem-priority/dmem-priority.service` | `25953b026dd5dcd8fbc585b98e195ccab8995dd9061653e618a148f878a494b1` |
| `dmem-priority/dmem-priority.conf` | `7dfd07d9b9628051f4ff450cff4edf29690e3d6c09b4581f4f867746e3c83f19` |
| `../power/optimizulina.py` (installed copy source) | `d7867bbc470e63fdef3a7d3e47aad795f0ebc2fd5a9dd6f8347c16cc61f5a0ed` |

The repository `dmem-priority.conf` carries newer shared-settings comments
(`7dfd…`); the live `/etc/dmem-priority.conf` keeps the preserved baseline content
(`01e7…`) as intended, so the two config files differ only by comments.

## Install / update / remove (optional, separate from power-control)

Run from a complete repository checkout (so `../power/optimizulina.py` is present):

```sh
sudo ./dmem-priority/install.sh     # deploy daemon, detector copy, unit, default config if absent
sudo ./dmem-priority/uninstall.sh   # disable/stop and remove the four artifacts
```

`install.sh` copies the daemon/unit with fixed modes, copies `../power/optimizulina.py`
to `/usr/local/lib/dmem-priority/optimizulina.py`, installs the default config only
when `/etc/dmem-priority.conf` is absent (preserving local settings), runs
`systemctl daemon-reload`, enables and restarts `dmem-priority.service`, and prints
the reboot caveat. `uninstall.sh` disables/stops the service, removes the four
artifacts (and the now-empty `/usr/local/lib/dmem-priority` directory), reloads
systemd, and prints the reboot caveat. Neither script is called by the root
power-control installers.

## Verification

- `bash -n dmem-priority/install.sh && bash -n dmem-priority/uninstall.sh`.
- `tests/test_dmem_component.py` runs the scripts in a temporary fake-root with a
  fake `systemctl` through the test-only environment overrides `DMEM_PRIORITY_ROOT`
  and `DMEM_PRIORITY_SYSTEMCTL` (unset for real use). It checks fixed modes, detector
  copy, config preservation, the four artifact paths, daemon-reload and
  enable/restart/disable/stop calls, no power-control file references, and that root
  `install.sh`/`uninstall.sh`/`scripts/*` never reference `dmem`.
- `tests/test_dmem_daemon.py` loads the daemon against a temporary fake cgroup/proc/
  config tree (`DMEM_PRIORITY_*` overrides are only for ad-hoc runs; the unit test
  sets module globals) and checks unified game protection, clearing on set exit,
  stale startup reconciliation, ProtonFixes/Steam/DSH non-protection, shared
  settings reload, and `+dmem` chain enablement.
- Static ownership check: `grep -n 'dmem' install.sh uninstall.sh scripts/*` returns
  no matches.
 The scripts are never run by tests or root power-control installers. The component
 was deployed live only in the explicitly user-approved 2026-12-20 action recorded
 above; see [`../docs/maintenance/rollout-and-rollback.md`](../docs/maintenance/rollout-and-rollback.md).
