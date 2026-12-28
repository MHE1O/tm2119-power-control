# Laptop state snapshot (2026-12-22)

Read-only inspection of the live TM2119 laptop on **2026-12-22 10:56 Europe/Moscow**,
after the 2026-12-20 deployment and reboot. A separately approved root install at
**2026-12-22 12:33** then deployed the top-bar UI/extension schema and the
HDR-preservation display helper; the post-deploy observations are recorded below.
This supersedes the pre-deployment 2026-12-19 snapshot (available in git history).
The inspections did not modify services, cgroups, drivers, display settings, or
installed files beyond the approved install.

Related docs:
[`dmem-game-vram-priority.md`](dmem-game-vram-priority.md) (full dmem design and
management), [`../../dmem-priority/README.md`](../../dmem-priority/README.md)
(component provenance and optional scripts),
[`../architecture/install-and-state.md`](../architecture/install-and-state.md)
(installed paths and state files), and
[`../maintenance/rollout-and-rollback.md`](../maintenance/rollout-and-rollback.md)
(deployment and rollback).

## Mesa RADV update and recovery (2026-12-28)

A routine Nobara update replaced `mesa-vulkan-drivers-git`
`27.0.0-5.git.20261209.d3d6efe.fc44` with
`27.0.0-6.git.20261222.6be795d.fc44` for both `x86_64` and `i686`. Both installed
RADV driver files changed while `/var/lib/tm2119-power/fixed-radv.manifest` still
held the previous build's hashes. The 64-bit driver passed the live fixed-behavior
probe, but the 32-bit driver was treated as unverified by the old helper and its
legacy payload was already retired, so `tm2119-cu-fix fix` exited non-zero, the
strict service `ExecStartPre` failed, and `tm2119-power-profile.service` entered a
restart loop with `org.tm2119.PowerPolicy` unavailable.

Immediate live recovery confirmed the package identity and integrity of both files
and refreshed the fixed-driver manifest to the 27.0.0-6 hashes; the service was
restarted and is `enabled`/`active`. Current fixed-driver state:

| Path | SHA-256 |
| --- | --- |
| `/usr/lib64/libvulkan_radeon.so` | `454e70e2dbece54d9a4ad500bd0ac09554c1153f822a5ac049da3c173f217dee` |
| `/usr/lib/libvulkan_radeon.so` | `94ab766a64427d351857d8c9b380177b3338d00c9b4c08c5fe8abdcf64901286` |

`/var/lib/tm2119-power/fixed-radv.manifest` records those two hashes. The
`radv-update-resilience` change (archived as
`openspec/changes/archive/2026-12-28-radv-update-resilience`) added package-sibling
verification, atomic manifest refresh in `fix`, and a non-fatal service
`ExecStartPre`. An approved `./install.sh` run on 2026-12-28 deployed the updated
helper and shared helpers: installed `/usr/local/bin/tm2119-cu-fix` SHA-256
`d38bb92d5ff0be7895e5aaeca8ff870bdc765839524bbaa2d381d08eeeb40ee1` and
`/usr/local/lib/tm2119-power/common.sh` SHA-256
`6957259aa6cdf2e0306b5637e34549cd068e9cd846bbc4829618ba260edd1cf6` match the
repository copies, and `/etc/systemd/system/tm2119-power-profile.service` has
`ExecStartPre=-/usr/local/bin/tm2119-cu-fix fix`. `tm2119-cu-fix check` reports both
drivers healthy, and `tm2119-power-profile` is enabled/active and owns
`org.tm2119.PowerPolicy`.

## Services and current policy

| Service | `is-enabled` | `is-active` |
| --- | --- | --- |
| `tm2119-power-profile.service` | `enabled` | `active` |
| `power-profiles-daemon.service` | `enabled` | `active` |
| `dmem-priority.service` | `enabled` | `active` |

- Boot: `2026-12-20 01:26:03` (uptime ~2 days 9.5 hours at the snapshot).
- `powerprofilesctl get` returned `balanced`; `/run/tm2119-power/state.json` shows
  AC power, automatic policy enabled, base/effective `balanced`
  (`automatic-ac`), no last/PPD errors, Optimizulina inactive (no game),
  performance apps inactive, scaling enabled but inactive, no PPD holds.
- Boot log: `tm2119-power-profile` started, applied `balanced`, and exported
  `org.tm2119.PowerPolicy`. One early `ShowProfile` warning occurred at 01:26:14
  before the Shell extension finished registering; the extension is now
  `ACTIVE` and `GetFocusedWindowState` responds.
- `/etc/tm2119-power/policy.conf` (701 bytes, SHA-256
  `101b2be1057d63ff189d579bcb495757592e296465bd229fb392c38f3d49015f`):
  `automatic_policy = true`, `remember_user_profile = false`,
  `refresh_60hz_battery = false`, **`game_disable_fractional_scaling = true`**.
  The last key remains opt-in/default-off in code; it was enabled live on
  2026-12-20 for the fullscreen-scaling test. It is persisted in `policy.conf`.

## Display and HDR state

- `eDP-1`: mode `2880x1800@90.001`, logical scale `1.6666666269302368`,
  position `(0, 0)`, transform `normal`, primary `yes`; single logical monitor.
- `gdctl show -p`: `color-mode ⇒ bt2100` (HDR), `rgb-range ⇒ auto`.
- `~/.config/monitors.xml` SHA-256
  `eee0b29f8440e04ec0141e7566341d10ba259685eca26c819d777e8ece5c6b2a`.
- No Black Mesa or other game process is running.

**HDR-preservation deployment (2026-12-22):** the 2026-12-20 pre-fix display helper
omitted `--color-mode` when it applied fullscreen scale `1`, temporarily dropping
HDR (`bt2100`). The approved root `./install.sh` at 2026-12-22 12:33 deployed the
fixed `display_layout.py`; its installed SHA-256
`5af1537a8aec2c511ab9547102c131fd6b714f0b37c647c7d0e8ae9f309cac13` matches the
repository copy. Read-only `gdctl show -p` after deployment still reports
`color-mode ⇒ bt2100`, `rgb-range ⇒ auto`, mode `2880x1800@90.001`, and logical
scale `1.6666666269302368`; `~/.config/monitors.xml` is unchanged
(`eee0b29f…`). Live fullscreen scale-apply/restore validation with a game remains
pending (Black Mesa was not running during the snapshot).

## Power-control deployment (2026-12-20)

`./install.sh` was run as root on 2026-12-20 (01:21–01:22) with user approval; the
laptop was restarted at 01:26. Deployed extension files match the repo:
`extension.js` `3bf10e81…`, `prefs.js` `70a5a802…`. The new shared detector
`/usr/local/lib/tm2119-power/optimizulina.py` is installed (`d7867bbc…`). The
installed `display_layout.py` is the pre-HDR-fix build noted above.

Black Mesa was run for live validation on 2026-12-20 01:33–01:37: Optimizulina
became active/fullscreen (`game_app_ids: ['362890']`), profile went to
`performance` (`game-ac`), inhibition became active, and the display moved from
scale `1.6666666269302368` to `1.0` with XWayland `3456x2160 → 2880x1800` when
`game_disable_fractional_scaling` was enabled mid-game. The run also exposed the
HDR omission fixed in the following deployment. The game was closed before end of
the session; the daemon returned to `balanced`.

**Top-bar UI/HDR deployment (2026-12-22 12:33):** `SUDO_ASKPASS="$HOME/.local/bin/omp-sudo-askpass" /usr/bin/sudo -A ./install.sh`
completed successfully with user approval. It left the fixed RADV drivers and
PPD action state unchanged, installed the fixed `display_layout.py`, staged and
schema-compiled `xiaomi-power-osd@mhe10`, and restarted
`tm2119-power-profile.service` (active, owning `org.tm2119.PowerPolicy`). The
installer reported that the running GNOME Shell had not yet loaded the updated
extension (`GetFocusedWindowState`/`GetUiVersion` probe), so the top-bar UI appears
after logout/login; the installed extension files and compiled schema are in place.
`policy.conf` was preserved byte-for-byte (701 bytes, SHA-256 `101b2be1…`,
`game_disable_fractional_scaling = true`), `powerprofilesctl get` returned
`balanced`, and `dmem-priority.service` remained enabled/active with its files
untouched.

Live power-control observations after the 2026-12-22 deployment:

| Path | Observed |
| --- | --- |
| `/usr/local/lib/tm2119-power/tm2119_power/` | installed package; `display_layout.py` `5af1537a…` (matches repo HDR fix) |
| `/usr/local/lib/tm2119-power/optimizulina.py` | `d7867bbc470e63fdef3a7d3e47aad795f0ebc2fd5a9dd6f8347c16cc61f5a0ed` |
| `~/.local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10/` | `extension.js` `11dbd258…`, `indicator.js` `ead7fc43…`, `prefs.js` `57d90fbd…`, `metadata.json` `e5f0e877…`, `stylesheet.css` `6c9ece54…`, schema XML `92aa2696…`, compiled schema `998b8095…`; Shell reload pending logout/login |
| `/etc/tm2119-power/policy.conf` | 702 bytes, `ddff75b5…`; `usb_autosuspend_enabled = false` (was 701 bytes/`101b2be1…` at install) |
| `/run/tm2119-power/state.json` | live policy snapshot; automatic AC `balanced`, Optimizulina inactive, scaling policy enabled but inactive, USB autosuspend disabled with no active devices |
| `/var/lib/tm2119-power/` | state dir (recovery/conflict/runtime state; preserved; no saved USB entries) |

Later on 2026-12-22, the user requested disabling USB efficiency so battery USB
power control behaves as on AC. `SetPolicy` persisted
`usb_autosuspend_enabled = false`; `GetStatus` reports
`side_effects.usb.enabled = false` and `active_devices = {}`, and no saved USB
restore entries remain in `runtime-state.json`.

## dmem-priority deployment (2026-12-20)

`dmem-priority/install.sh` was run as root on 2026-12-20 with user approval.
`/etc/dmem-priority.conf` was preserved; the new daemon and shared detector copy
were installed and the service was restarted; the reboot at 01:26 then re-enabled
the dmem controller chain and reset accounting. Boot log recorded `+dmem` on the
root/user/session/app chain; no errors. Current files:

| Path | SHA-256 |
| --- | --- |
| `/usr/local/sbin/dmem-priority` | `030b86225224f63ebadbf573f7acdee91e57ddc01b4d5b9786481a7342c18ae7` (matches repo) |
| `/usr/local/lib/dmem-priority/optimizulina.py` | `d7867bbc470e63fdef3a7d3e47aad795f0ebc2fd5a9dd6f8347c16cc61f5a0ed` (matches repo) |
| `/etc/systemd/system/dmem-priority.service` | `25953b026dd5dcd8fbc585b98e195ccab8995dd9061653e618a148f878a494b1` (unchanged) |
| `/etc/dmem-priority.conf` | `01e766ead6ba57455b701db9fc4eea2c2420e15233f39993740d8d2ae8a467a4` (preserved) |

The live config still has the defaults (`PROTECT_MIB=1536`, `DETECT_WINE_PROTON=1`,
empty `EXTRA_GAME_GLOBS=`); the repo copy of the config carries the newer shared-
settings comments and is intentionally not copied over an existing live config.
The new daemon cleared stale game protection on app-slice scopes outside the current
game set (including `dsh-subprocess-*`). During the 2026-12-20 Black Mesa run it
protected the game scope (`app-steam-app362890-11680.scope`) at 1.5 GiB. Known
remaining detection edge: `steam-runtime-launch-client`/`steam-runtime-supervisor`
in `app-gnome-steam-*` still carry Steam launch markers, so that Steam client scope
is also classified as a game scope/protected until a separate helper-list fix.

## Pending follow-ups

1. Log out and back in to load the updated extension in GNOME Shell, then verify the
   top-bar indicator/popup, `GetUiVersion` (`'2'`), and **Appearance** placement
   preferences. With the now-deployed HDR fix, verify Black Mesa fullscreen scaling
   applies automatically with the switch on, `color-mode bt2100`/`rgb-range auto`
   survive apply and restore, and close the game afterward.
2. Fix the Steam helper-scope classification (`steam-runtime-launch-client`/
   `steam-runtime-supervisor`) separately and redeploy `dmem-priority` + power
   daemon.
3. Decide whether `game_disable_fractional_scaling` should become default-on for
   fresh installs; it is currently opt-in/default-off but enabled and persisted
   live. The first Black Mesa launch on 2026-12-20 did not scale because the switch
   was still off until the test enabled it.

## Read-only health checks

```sh
systemctl is-enabled tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service
systemctl is-active  tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service
systemctl status tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service --no-pager
busctl --system status org.tm2119.PowerPolicy
powerprofilesctl get
sudo tm2119-power-profile status
journalctl -u tm2119-power-profile.service -b --no-pager
journalctl -b -u dmem-priority.service --no-pager
gdctl show -p
sha256sum /etc/dmem-priority.conf /usr/local/sbin/dmem-priority /usr/local/lib/dmem-priority/optimizulina.py /usr/local/lib/tm2119-power/optimizulina.py
sha256sum dmem-priority/dmem-priority dmem-priority/dmem-priority.service dmem-priority/dmem-priority.conf
modinfo -n acpi_call
```

`tm2119-power-profile status` is read-only but its installed wrapper uses `sudo` for
non-root callers; read `/run/tm2119-power/state.json` or run it interactively.
Do not reboot, disable services, or modify cgroups/drivers/display settings without
the user's consent; live redeployment is a separate, explicitly approved action.
