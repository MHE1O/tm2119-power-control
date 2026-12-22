# dmem game VRAM priority — TM2119

**First installed:** 2026-12-18 15:10–15:23 Europe/Moscow
**Live redeployed:** 2026-12-20 (updated daemon + shared detector copy; config preserved)
**Service state:** `dmem-priority.service` is **enabled** and **active** (verified 2026-12-22);
the dmem controller chain was re-enabled at the 2026-12-20 01:26 reboot.
**Scope:** system-level; maintained as the `dmem-priority/` component; see
[`dmem-priority/README.md`](../../dmem-priority/README.md).
**Last verified:** 2026-12-22 (read-only state/hashes; see [`laptop-state.md`](laptop-state.md))

> **Current deployment (2026-12-20):** the maintained `dmem-priority/` daemon
> (`030b8622…`) and shared Optimizulina detector copy (`d7867bbc…`) are live;
> `/etc/dmem-priority.conf` was preserved (`01e766ea…`) and the unit is unchanged
> (`25953b02…`). The maintained component uses the shared detector documented in
> [`../architecture/optimizulina.md`](../architecture/optimizulina.md), clears
> protection from scopes leaving the game set, reconciles stale game protection at
> startup, and reloads shared detection settings. The 2026-12-18/19 sections below
> are historical context; the current state is in §5 and
> [`laptop-state.md`](laptop-state.md).

---

## 1. Why this exists (short version)

Black Mesa (Steam app **362890**) crashed at **2026-12-18 14:11:40** with a
memory/allocation-style error. The logs show it was **not a host OOM**:

| Evidence | Value |
|---|---|
| Black Mesa app scope | `app-steam-app362890-232428.scope`, 13:31:25–14:11:40 (40m15s) |
| Scope peak memory | **4.1 GiB RAM**, 293.7 MiB swap |
| Kernel OOM / systemd-oomd kill | **none** for 362890; no `Failed with result`, no coredump |
| Binary | `bms.exe` is **PE32 i386, 32-bit, Large-Address-Aware** → **4 GiB user address space** |
| Launch options | `%command% -novid -w 1920 -h 1200 -fullscreen` |
| Host memory at the time | 13 GiB RAM + 16 GiB swap (8 GiB zram zstd + 8 GiB swapfile) |

The only host OOM on this boot was **s&box** (`sbox`, app **590830**) at
**2026-12-17 21:28**, 5.7 GiB scope peak, before the zram repair on Dec 18 at
11:43. It was not Black Mesa.

The relevant constraint is **GPU memory**:

- UMA/VRAM carveout: **2 GiB** (BIOS max is 2 GiB; no 4 GiB option).
- GTT (dynamic shared memory backed by system RAM): **6.66 GiB**.
- At desktop idle, **~1.75–1.86 GiB of the 2 GiB VRAM** is held by
  GNOME Shell/Xwayland + Steam webhelper + DeepSeek Harness + Telegram, leaving
  ~0.15–0.25 GiB for a 1920×1200 game.
- `dmem.current` (root) accounts this as `drm/0000:03:00.0/vram`; amdgpu is
  wired into the kernel's **`dmem` device-memory cgroup controller**
  (`CONFIG_CGROUP_DMEM=y` in 7.3.8-201.nobara.fc44).

`dmem` priority addresses the VRAM part. It cannot lift the 32-bit 4 GiB
address-space limit; if Black Mesa still crashes with the same message, lower
its resolution or use Windows.

---

## 2. What is installed

### Root files

| Path | Purpose |
|---|---|
| `/usr/local/sbin/dmem-priority` | Python 3 root daemon, runs continuously |
| `/usr/local/lib/dmem-priority/optimizulina.py` | Self-contained shared Optimizulina detector copy (installed 2026-12-20; matches repo) |
| `/etc/systemd/system/dmem-priority.service` | systemd unit, `WantedBy=multi-user.target`, `Restart=always` |
| `/etc/dmem-priority.conf` | Optional user config (installed only if absent) |

The maintained in-repo copies are `dmem-priority/dmem-priority`,
`power/optimizulina.py`, `dmem-priority/dmem-priority.service`, and
`dmem-priority/dmem-priority.conf`;
optional component scripts are `dmem-priority/install.sh` and
`dmem-priority/uninstall.sh` (see [`dmem-priority/README.md`](../../dmem-priority/README.md)).
The root TM2119 `install.sh`/`uninstall.sh` never reference or manage this component.

The unit is **enabled** and starts at boot. `systemd 259` does not manage
`dmem`, so the daemon itself enables the controller across the cgroup chain:

```
/sys/fs/cgroup
  → user.slice
    → user-1000.slice
      → user@1000.service
        → session.slice
        → app.slice
```

It checks every 0.5 s and re-adds `+dmem` if systemd resets the chain at
login/logout or on reload.

### What the daemon does

Every 0.5 s it:

1. Ensures `dmem` is enabled on the chain above (root must do this; systemd
   does not delegate or manage `dmem`).
2. Finds game scopes under
   `/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice`
   (see detection below).
3. For each game scope, sets:
   - `dmem.min` = `PROTECT_MIB` (default **1536 MiB**)
   - `dmem.low` = `PROTECT_MIB`

`dmem.min` is hard protection; `dmem.low` is best-effort protection. That makes
amdgpu's TTM eviction prefer **other** cgroups' device memory when the 2 GiB
UMA is under pressure. It does **not** reserve VRAM for a game that is not
using it, and it does not cap background apps.

**No changes** to CPU, GPU clocks/power, power profiles, zram/swap, Steam
config, game files, or `tm2119-power-control` are made by this service.

---

## 3. Game detection ("all games")

### 2026-12-18 live snapshot rules

Default patterns (scope basename, under `app.slice`):

| Scope pattern | Covered |
|---|---|
| `app-steam-app*-*.scope` | **All Steam games**, e.g. `app-steam-app362890-232428.scope`, `app-steam-app892970-…` |
| `app-steam-[0-9]*-*.scope` | Alternate Steam game scope naming |
| `app-gnome-lutris-*.scope`, `app-lutris-*.scope` | Lutris |
| `app-gnome-heroic-*.scope`, `app-heroic-*.scope` | Heroic |
| `app-gnome-bottles-*.scope`, `app-bottles-*.scope` | Bottles |
| `app-gnome-gamescope-*.scope`, `app-gamescope-*.scope` | Gamescope |
| **any app.slice scope containing `wine*`, `proton*`, or `gamescope*` processes** | Non-Steam Wine/Proton games (process scan) |

Not protected by default (confirmed):

- `app-gnome-steam-*.scope` — Steam client/webhelper
- `app-gnome-dsh*.scope`, `app-dsh*.scope`, `dsh-subprocess-*.scope` — DeepSeek Harness
- `app-flatpak-org.telegram.desktop-*.scope` — Telegram
- `ptyxis-*.scope`, portals, file manager, terminals

**Native games launched outside those launchers** (no Steam/Lutris/Heroic/
Bottles/Gamescope scope and no Wine/Proton process) are not auto-detected. Add
their scope glob to `/etc/dmem-priority.conf`:

```ini
EXTRA_GAME_GLOBS="app-gnome-my-game-*.scope app-gnome-another-*.scope"
```

Other config keys:

```ini
PROTECT_MIB=1536          # protected VRAM per game scope; useful range ~1024–1800
DETECT_WINE_PROTON=1      # set 0 to disable the process scan
```

Apply after editing: `sudo systemctl restart dmem-priority`.

### Maintained repository copy: shared Optimizulina detection

The repo copy replaces its duplicate launcher/Wine rules and its `proton*` scan with
the canonical `power/optimizulina.py` detector (installed copy at
`/usr/local/lib/dmem-priority/optimizulina.py`) so dmem and the TM2119 power daemon use
the same game set:

- Steam per-game/lanuncher scopes, Steam markers/fallback (including Flatpak/native
  Steam scopes while a marked game runs), Lutris, Heroic, Bottles, Gamescope, and
  app-slice Wine/Proton game processes are games.
- Steam client/helper, Proton and ProtonFixes, `wineserver`, launcher-helper, and DSH
  scopes are never games or protected; this fixes the known ProtonFixes false
  positive on a Steam/DSH scope.
- Any app-slice scope under the configured desktop-user slice that is not in the
  current game set has non-zero `dmem.min`/`dmem.low` protection for this VRAM region
  reset to 0 every reconcile, including stale protection left by a previous run;
  the clear is logged. This enforces "only Optimizulina game scopes are protected".
  dmem targets user-1000's app slice; the power daemon can discover other user
  slices with the same rules, but protection remains single-desktop-user.
- `EXTRA_GAME_GLOBS` and `DETECT_WINE_PROTON` are shared with the power daemon and
  reload when `/etc/dmem-priority.conf` changes (`PROTECT_MIB` stays dmem-only).
  See [`../architecture/optimizulina.md`](../architecture/optimizulina.md) for the
  full classification, settings, and reload rules.

---

## 4. Verification performed

Service:

```text
systemctl is-enabled dmem-priority  -> enabled
systemctl is-active  dmem-priority  -> active
```

Dummy-scope tests on **2026-12-18 15:22–15:23** (temporary cgroups under
`app.slice`, all removed afterwards):

| Dummy scope | Result |
|---|---|
| `app-steam-app892970-dmtest.scope` | `dmem.min`/`dmem.low` = **1,610,612,736** (1.5 GiB) ✔ |
| `app-steam-892970-dmtest.scope` | 1,610,612,736 ✔ |
| `app-gnome-lutris-dmtest.scope` | 1,610,612,736 ✔ |
| `app-gnome-mygame-dmtest.scope` with a process named `wine64-preloade` | 1,610,612,736 ✔ (process-based detection) |
| `app-gnome-steam-dmtest.scope` | 0 — not protected ✔ |
| `app-gnome-dsh-dmtest.scope` | 0 — not protected ✔ |
| existing `app-gnome-steam-165693.scope` | 0 — not protected ✔ |

`dmem` charging behavior:

- `glxgears` launched in a scope charged **21.7 MB** to that scope's
  `dmem.current`; root total moved accordingly.
- **Existing** VRAM allocations made before `dmem` was enabled on Dec 18 stay
  charged to the **root** cgroup until those apps restart or the machine
  reboots. At test time root still held ~1.8 GiB while new charges appeared in
  individual scopes. A reboot gives clean per-scope accounting; the service
  re-enables `dmem` at boot.
- A bug in the first Wine-detection version (`/proc/<pid>/cgroup` paths are
  relative to `/sys/fs/cgroup`, not `/sys/fs/cgroup`-prefixed) was found and
  fixed; the Wine test above passes after reinstall.

The final all-games plus shared-detection service was exercised with a **real**
Black Mesa launch on 2026-12-20 during fullscreen-scaling validation: the game
scope `app-steam-app362890-11680.scope` received `dmem.min`/`dmem.low` 1.5 GiB;
`dsh-subprocess-*` scopes stayed at 0 and stale protection was cleared. That run
also exposed the Steam-launch-helper scope edge noted in §5. The dummy scopes
above remain the repeatable regression coverage.

---

## 5. Current state (2026-12-22)

- `dmem-priority.service`: **enabled + active**, root daemon; verified after the
  2026-12-20 01:26 reboot and again on 2026-12-22.
- Deployment: updated daemon `030b8622…` and detector copy `d7867bbc…` live;
  unit `25953b02…` unchanged; `/etc/dmem-priority.conf` preserved (`01e766ea…`).
- `dmem` controller: enabled through `root → user.slice → user-1000.slice →
  user@1000.service → session.slice/app.slice`; boot log shows `+dmem`.
- Config: `/etc/dmem-priority.conf` with defaults (`PROTECT_MIB=1536`,
  `DETECT_WINE_PROTON=1`, `EXTRA_GAME_GLOBS=`).
- Background caps: **none** (the daemon only sets `dmem.min`/`dmem.low` on game
  scopes; it does not set `dmem.max` anywhere).
- Black Mesa / other games: **not running** at the 2026-12-22 snapshot. During the
  2026-12-20 01:33–01:37 fullscreen-scaling validation, the game scope
  `app-steam-app362890-11680.scope` was protected at 1.5 GiB; `dsh-subprocess-*`
  scopes remained 0 and stale protection from earlier scopes was cleared.
- Known detection edge: the Steam client scope `app-gnome-steam-7735.scope` was also
  classified as a game scope and protected at 1.5 GiB because
  `steam-runtime-launch-client`/`steam-runtime-supervisor` in it carry Steam launch
  markers; a separate helper-list fix is pending (see `laptop-state.md`).
- `tm2119-power-control`: deployed 2026-12-20; the HDR-preservation fix is merged
  in the repo but not yet installed (see `laptop-state.md`).
- `gamemode`: package installed, `gamemoded` **inactive**; not used/enabled by
  this setup (see §7).
- The 2026-12-18 root-charged VRAM (~1.8 GiB) was cleared by the 2026-12-20 reboot;
  the 2 GiB UMA, 2 GiB BIOS max, 32-bit Black Mesa limit, and zram repair are
  unchanged.

---

## 6. Managing / checking / removing

### Repository component (preferred for changes)

The in-repo component lives in [`dmem-priority/`](../../dmem-priority/README.md):
`dmem-priority/install.sh` deploys the daemon, the self-contained
`/usr/local/lib/dmem-priority/optimizulina.py` detector copy (from
`../power/optimizulina.py`), unit, and config (preserving an existing
`/etc/dmem-priority.conf`), runs `systemctl daemon-reload`, enables/restarts the
service, and prints the reboot caveat; `dmem-priority/uninstall.sh` disables/stops the
service, removes those artifacts, and reloads systemd. Neither is invoked by the root
TM2119 `install.sh`/`uninstall.sh`, and neither touches power-control files.
Running either against the live system requires explicit user consent.

### Check

```sh
systemctl status dmem-priority --no-pager
journalctl -u dmem-priority -n 30 --no-pager
cat /sys/fs/cgroup/dmem.current
# per-scope:
for d in /sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/*.scope; do
  [ -r "$d/dmem.current" ] || continue
  printf '%-45s %s\n' "$(basename "$d")" "$(cat "$d/dmem.current")"
done
# controller enabled?
cat /sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/cgroup.subtree_control
```

For a running game, its scope should show `dmem.min`/`dmem.low` =
`drm/0000:03:00.0/vram 1610612736` (or the configured value) and non-zero
`dmem.current`.

### Control

```sh
sudo systemctl restart dmem-priority     # apply config changes
sudo systemctl stop dmem-priority        # stop (does not remove controllers until reboot)
sudo systemctl disable --now dmem-priority
```

### Rollback / uninstall

Equivalent to `sudo ./dmem-priority/uninstall.sh`, or manually:

```sh
sudo systemctl disable --now dmem-priority.service
sudo rm -f /etc/systemd/system/dmem-priority.service \
           /usr/local/sbin/dmem-priority \
           /usr/local/lib/dmem-priority/optimizulina.py \
           /etc/dmem-priority.conf
sudo rmdir /usr/local/lib/dmem-priority 2>/dev/null || true
sudo systemctl daemon-reload
```

Then **reboot** to reset the `dmem` controller enablement and any `dmem.min`/
`dmem.low`/`dmem.max` values. Existing game scopes have their values only for
the life of the scope; without a reboot the controller remains enabled
(harmless accounting) but no unit manages it.

Do not remove/restart the service or reboot without user consent. `pkexec` root
authentication is available to the interactive user; the account has no
passwordless sudo.

---

## 7. GameMode (not enabled)

`gamemode` 1.8.2 is installed (`gamemoderun`, `gamemoded`); `gamemoded` is
**inactive**. It is a **performance switcher**, not a memory manager:
CPU governor/priority, GPU performance level/DPM, screensaver inhibition,
optional custom start/end scripts, then restore on exit. It does **not** touch
VRAM, `dmem`, or the 32-bit address space. `tm2119-power-control` already owns
power-profile handling; enabling GameMode could conflict with it. It was
**not** enabled and is not needed for this fix.

---

## 8. Limitations / what still may crash

1. **32-bit address space:** Black Mesa is a 32-bit PE32 LAA executable (4 GiB
   virtual address space). `dmem` only affects VRAM; it cannot raise that
   ceiling. If the same memory/allocation crash returns, lower Black Mesa’s
   resolution/settings (it is currently forced to 1920×1200 fullscreen via
   launch options) and/or use Windows. 64-bit build is not installed.
2. **2 GiB UMA max:** BIOS offers no 4 GiB option. `dmem` can only prioritize
   within 2 GiB; GTT (6.66 GiB) is shared system RAM, not dedicated VRAM.
3. **Pre-existing allocations:** old VRAM charges at root are not recharged;
   reboot (with service re-enabling `dmem`) for clean per-scope accounting.
4. **Background apps not capped:** if the game still cannot get enough VRAM,
   close DSH/Telegram/Steam webhelper or (future) add `dmem.max` caps for
   background scopes. The current service protects games, it does not evict
   background at idle.
5. **No true per-process VRAM priority** exists in amdgpu/Mesa/DXVK/GameMode/
   LACT/MangoHud; `dmem` is the kernel mechanism that does it. systemd 259 does
   not manage `dmem`; this custom root service does.
6. **Scope coverage:** native games outside Steam/Lutris/Heroic/Bottles/
   Gamescope/Wine/Proton need `EXTRA_GAME_GLOBS` in the config, shared with the
   power daemon in the maintained repo copy.

---

## 9. Timeline

| Time (Moscow, 2026-12-18) | Event |
|---|---|
| 11:43 | zram fixed live (8 GiB zstd + 8 GiB swapfile) |
| 13:25–13:29 | Black Mesa first run, 3.2 GiB scope peak, no failure |
| 13:31:25–14:11:40 | Black Mesa second run; 4.1 GiB peak / 293.7 MiB swap; no OOM/oomd/coredump; ended with memory/allocation error message |
| 14:12 | User asks to check the “memory kill”; investigation finds only s&box host OOM from Dec 17 |
| 15:10 | Root `dmem` controller enabled (via `pkexec`); amdgpu VRAM accounted |
| 15:14 | First service version installed (Black Mesa 362890 only, 1.5 GiB protection) |
| 15:22 | All-games service installed + `/etc/dmem-priority.conf` |
| 15:23 | Wine/process detection path bug fixed; all dummy-scope tests pass |
| 15:24 | Documentation written; 15:31 moved into `~/tm2119-power-control` (this project) |
| 2026-12-19 | Adopted as the in-repo `dmem-priority/` component (byte-for-byte snapshot; live service unchanged; hashes in `docs/operations/laptop-state.md`) |
| 2026-12-19 | Updated repository component to use the shared Optimizulina detector, clear protection on game-set exit, reconcile stale startup protection, and reload shared detection settings; live service still unchanged until separate approved redeploy |
| 2026-12-20 01:21–01:26 | User-approved `./install.sh` and `dmem-priority/install.sh` deploys; config preserved; reboot at 01:26 re-enabled `+dmem` and reset accounting |
| 2026-12-20 01:33–01:37 | Black Mesa fullscreen-scaling validation; game scope protected at 1.5 GiB; HDR-omission bug found; game closed afterwards |
| 2026-12-22 | HDR-preservation fix merged in repo (not yet installed); read-only state snapshot in `docs/operations/laptop-state.md` |
