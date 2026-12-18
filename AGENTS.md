# Agent notes — TM2119 workspace

Current folder: `/home/mhe10/tm2119-power-control` (the original project; these
docs were moved here from the workspace archive on 2026-12-18).

## System setup installed 2026-12-18: dmem game VRAM priority

A **root** system service was installed at the user's request to give games
VRAM priority on this 2 GiB-UMA laptop. It is **outside** this project; no
source code was modified — only these two documentation files were added.

- **Service:** `dmem-priority.service` — **enabled** and **active**.
- **Daemon:** `/usr/local/sbin/dmem-priority` (root Python 3, 0.5 s loop).
- **Config:** `/etc/dmem-priority.conf` (`PROTECT_MIB=1536`,
  `DETECT_WINE_PROTON=1`, `EXTRA_GAME_GLOBS=`; installed if absent).
- **What it does:** enables the kernel `dmem` device-memory cgroup controller
  across the user cgroup chain and sets `dmem.min`/`dmem.low` = **1.5 GiB** on
  detected game scopes, so amdgpu TTM evicts other cgroups' VRAM first when the
  2 GiB UMA is under pressure.
- **Games covered:** all Steam games (`app-steam-app*-*.scope`), Lutris,
  Heroic, Bottles, Gamescope scopes, and any `app.slice` scope containing
  `wine*`/`proton*`/`gamescope*` processes. Steam client (`app-gnome-steam-*`),
  DSH (`app-gnome-dsh*`), Telegram and terminal scopes are **not** protected.
  Other native games: add scope globs to `EXTRA_GAME_GLOBS` in the config.
- **No background caps**, no CPU/GPU/power changes; **GameMode is inactive and
  not enabled**.
- **State note:** VRAM allocated before `dmem` was enabled stays charged to the
  root cgroup until apps restart or reboot; a reboot gives clean per-scope
  accounting (service re-enables at boot). Black Mesa has not been relaunched
  since the final service install; dummy-scope tests passed.
- **Known limit:** 2 GiB UMA (BIOS max 2 GiB, no 4 GiB option); dmem cannot fix
  Black Mesa's 32-bit 4 GiB address-space limit. The only host OOM on this boot
  was **s&box** (app 590830) on Dec 17 21:28 before the zram fix — **not** Black
  Mesa (362890), which had no OOM/oomd/coredump.

**Before changing or removing any of this, read the details and rollback in
[`dmem-game-vram-priority.md`](dmem-game-vram-priority.md).** Do not reboot,
disable the service, or modify system cgroups without the user's consent.

## Other documents

- `dmem-game-vram-priority.md` — full design, detection, tests, state,
  management and rollback for the dmem setup (read this before changing it).
- `~/tm2119-power-control-archive/desktop-crash-analysis.md` and its
  `diagnostics/` — older 2026-12-07 GNOME Shell/Rounded Window Corners and host
  OOM investigation, unrelated to dmem.
