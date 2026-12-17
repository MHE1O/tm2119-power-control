# TM2119 Power Control

Native Linux power-policy control for the **Xiaomi Book Pro 14 2022 (TM2119 / XMCC2119)** with a Ryzen 6000 Rembrandt APU.

It connects Xiaomi's firmware profile table to GNOME: **Fn+K**, GNOME Quick Settings, hardware power limits, CPU energy-performance preference, Steam/performance-app activity overrides, low-battery rules, managed battery side effects, and a native GNOME Shell OSD stay synchronized in both directions.

> **Model-specific software:** use only on TM2119 / XMCC2119. The ACPI methods and profile values are not generic Xiaomi laptop controls.

## Features

- **Eco / Power Saver:** 20 W slow PPT, 35 W fast PPT, `power` EPP.
- **Balanced:** 48 W slow PPT, 60 W fast PPT, `balance_performance` EPP (`balance_power` on battery).
- **Turbo / Performance:** 54 W slow PPT, 65 W fast PPT, `performance` EPP.
- One automatic power-policy owner: default AC `balanced`, battery `power-saver`, manual selection precedence, and configurable remembered manual profiles.
- Steam game detection for native and Flatpak Steam plus performance-app detection by desktop app ID, with AC-only PPD `performance` holds and idle/screensaver inhibition.
- Configurable low-battery `power-saver` rule (default 20%) with fixed warn-during-game-then-apply-after-exit behavior and fixed manual-choice-wins-until-AC behavior.
- Managed battery side effects: opt-in same-resolution 60 Hz display refresh (default off because mode switching blanks the screen briefly), opt-in brightness cap (default off), USB autosuspend whitelist (Logitech receiver and SD reader by default), `xray-failover.timer` 30 s battery drop-in, idle inhibition, and opt-in PPD `amdgpu_dpm` action management (default off because forcing GPU clocks low in power-saver makes desktop/browser compositing laggy).
- Extension settings UI (`prefs.js`) with live policy/status editing through a validated system D-Bus API and desktop-user-scoped polkit rule.
- OSD-only notifications: profile changes use `ShowProfile`; low-battery warnings use `ShowWarning`; no desktop notifications.
- Event-driven synchronization through PPD/UPower D-Bus signals and ACPI generic-netlink, with only a 2 s EC STNM fallback poll and no `gdbus`/ACPI 0.5 s idle loop.
- Automatic dependencies, patched PPD build, `acpi_call` setup, CLI, systemd service, conflict migration, and user extension installation.
- Upstream-fixed distribution RADV provisioning for Rembrandt systems whose empty second shader array previously restricted pixel shaders to two of six CUs in older Mesa builds. The installer detects the affected topology, verifies fixed distribution RADV packages for every installed 64-bit and i686 driver path (including the Nobara conflicting-provider package swap), records per-path verified hashes, and leaves fixed drivers intact instead of compiling Mesa from source.
- Arch Linux, Fedora / Nobara, and Ubuntu / Debian package-manager support.

## Installation

Run from a logged-in GNOME desktop session. The installer requests root privileges with `sudo` when necessary.

**Arch Linux**

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git && cd tm2119-power-control && ./install.sh
```

**Fedora / Nobara**

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git && cd tm2119-power-control && ./install.sh
```

**Ubuntu / Debian**

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git && cd tm2119-power-control && ./install.sh
```

The installer:

1. Installs ACPI, Python, Python D-Bus/GLib (`python-dbus`/`python-gobject`, `python3-dbus`/`python3-gobject`, or `python3-dbus`/`python3-gi`), PPD, polkit, compiler, `dkms`, exact headers for the running kernel (`kernel-devel-$(uname -r)` plus `kernel-devel-matched`, matching `linux*-headers`, or `linux-headers-$(uname -r)` plus a probed meta-package), and the distribution's kernel-header meta-package.
2. Compiles `acpi/tm2119-runtime.dsl` with `iasl` into `.build/tm2119-runtime.aml` (the gitignored build directory, so installing never modifies tracked files) and installs the resulting AML from there.
3. Builds the pinned, TM2119-patched `power-profiles-daemon` and installs its systemd override.
4. Detects whether the installed Rembrandt RADV drivers are upstream-fixed. When any installed driver path is unfixed, it resolves a fixed distribution package for every installed architecture (64-bit and i686), downloads and extracts each candidate into a temporary sandbox, loads the extracted 64-bit driver through a temporary `VK_DRIVER_FILES` ICD to confirm the fixed `min_good_cu_per_sa` behavior, verifies the matching 32-bit candidate build/version, and only then transactionally installs or swaps the provider packages. On Nobara/Fedora a conflicting `mesa-vulkan-drivers-git-freeworld` provider is swapped for the fixed `mesa-vulkan-drivers-git` package without a full-system upgrade. If no fixed distribution candidate is available for any installed architecture, installation fails with guidance and leaves the current driver and legacy recovery state unchanged; no Mesa source build is attempted.
5. Installs `tm2119-cu-fix` from the repository script, verifies every installed RADV driver path after provisioning, and records each verified fixed driver SHA-256 in `/var/lib/tm2119-power/fixed-radv.manifest`. Once every path is verified upstream-fixed, legacy custom payloads, pre-fix backups, legacy manifests, and old Vulkan override files are retired without overwriting fixed drivers.
6. Installs the bundled `acpi_call` source at `/usr/src/tm2119_acpi_call-1.2.2/` and registers it with DKMS as `tm2119_acpi_call/1.2.2` so kernel-update hooks rebuild it automatically. If an existing managed DKMS or akmods `acpi_call` provider is present, it is reused without duplicate registration; non-provider legacy `/lib/modules/*/extra/acpi_call.ko` files and the old `/usr/local/lib/tm2119-power/acpi_call.ko` fallback copy are migrated/removed so automatic provisioning is the single path.
7. Installs `/usr/local/bin/tm2119-acpi-provision` and enables the root policy service, `/usr/local/bin/tm2119-power-profile`, its Python modules, and service pre-start hooks that recover `acpi_call` and verify every installed RADV driver path before startup.
8. Installs the system D-Bus policy (`/etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf`), polkit action (`org.tm2119.power-policy.modify`), and a polkit rule scoped to the installer's desktop user, then reloads/restarts the system bus before starting the service so it can own `org.tm2119.PowerPolicy`.
9. Ensures the patched PPD service is running, then runs the conflict-migration helper: records prior states once, stops/disables/masks `falcond.service`, migrates supported `auto-power-profile@dmy3k.github.io` settings into a new policy config without overwriting an existing one, disables the old extension while keeping it installed, disables GSD low-battery automation, and keeps the supported PPD `amdgpu_dpm` action at its recorded state unless `amdgpu_dpm_enabled` is enabled (default off).
10. Installs/updates the `xiaomi-power-osd@mhe10` extension (OSD plus `prefs.js` settings UI and `ShowWarning`) and keeps it enabled.
11. Starts `tm2119-power-profile.service` after migration and verifies that it owns `org.tm2119.PowerPolicy`.

An internet connection is required for package installation, the pinned PPD source build, and fixed RADV package downloads when an installed driver is not already upstream-fixed. With Secure Boot enabled, DKMS signs `acpi_call` with its generated MOK key; if that key is not yet enrolled, installation warns instead of aborting and prints the enrollment command (`sudo mokutil --import /var/lib/dkms/mok.pub`). Complete the MOK enrollment during the next reboot; the service retries module loading automatically after enrollment.

Restart games and other running Vulkan applications after installation. No custom Vulkan ICD, `VK_ICD_FILENAMES`, login-cycle, or desktop environment change is required.

After a kernel update, `acpi_call` is rebuilt automatically by the distribution's DKMS kernel hooks; no manual ACPI build or `./install.sh` rerun is required. The service's pre-start helper `/usr/local/bin/tm2119-acpi-provision` also self-heals a missing module by trying `modprobe acpi_call`, then a scoped `dkms build -m tm2119_acpi_call -v 1.2.2 -k $(uname -r)` plus `insmod`, then a direct compile from `/usr/src/tm2119_acpi_call-1.2.2/` against `/lib/modules/$(uname -r)/build` into `/run/tm2119-power/acpi-call/$(uname -r)`. It never invokes a package manager, runs `dkms install`/unscoped autoinstall, or regenerates initramfs; if matching headers are missing it exits non-zero with an actionable journal message.

After a distribution Mesa update, re-run `./install.sh`: if the new driver is already upstream-fixed it is left unchanged; if a repository provides a fixed RADV package it is sandbox-verified and installed for every installed architecture; if no fixed candidate exists the installer fails with guidance instead of building Mesa from source. The provisioning helper is `scripts/provision-fixed-radv.sh`; `tm2119-cu-fix check` reports per-path health, `tm2119-cu-fix fix` leaves verified fixed drivers untouched and fails loudly if an installed path is unfixed/unverified or its legacy payload is missing, `tm2119-cu-fix restore` leaves fixed drivers untouched while allowing hash-verified legacy rollback, and `tm2119-cu-fix retire-legacy` retires legacy artifacts only after every installed path is verified fixed. For staging/testing, `DESTDIR=/path/to/stage` stages an installation without root privileges; the test suite uses the test-only overrides `TM2119_RADV_DRIVER_PATHS`, `TM2119_RADV_DRIVER`, `TM2119_RADV_FIXED_MANIFEST`, `TM2119_VULKANINFO`, and `TM2119_PACKAGE_MANAGER` to point scans, manifests, probes, and package operations at sandbox fixtures; they are not needed for normal installs.

### ACPI module recovery and troubleshooting

`tm2119-power-profile.service` runs `/usr/local/bin/tm2119-acpi-provision` as an `ExecStartPre` step before the RADV fix and the policy daemon. A healthy `/proc/acpi/call` or a successful `modprobe acpi_call` returns immediately without building. Otherwise the helper builds only `tm2119_acpi_call/1.2.2` for the running kernel or compiles the installed source directly with the running kernel's headers. Manual recovery uses the same helper:

```sh
sudo /usr/local/bin/tm2119-acpi-provision
journalctl -u tm2119-power-profile.service -b
```

If headers are missing, the journal names `/lib/modules/$(uname -r)/build`; reinstall the distribution's kernel headers/meta-package. If Secure Boot rejects the module signature, the journal reports a signature/MOK failure and prints `sudo mokutil --import /var/lib/dkms/mok.pub`; enroll the key and reboot. The helper never runs a package manager from boot.

## Usage

Use **Fn+K**, GNOME Quick Settings, the extension settings UI, or:

```sh
tm2119-power-profile status
tm2119-power-profile set power-saver
tm2119-power-profile set balanced
tm2119-power-profile set performance
tm2119-power-profile cycle
tm2119-power-profile osd balanced
```

`set` and `cycle` select manual profiles through the running daemon's `org.tm2119.PowerPolicy.SelectProfile` D-Bus method, so the selection is recorded even when PPD treats the requested profile as a no-op because it already matches the held effective profile. When the service is stopped, they fall back to PPD's `powerprofilesctl set`. `apply` remains an explicit root maintenance escape hatch that writes the EC/HAC1 profile without changing GNOME; while the daemon runs, its EC STNM polling treats the resulting firmware change as a manual selection.

Check service health with:

```sh
systemctl status tm2119-power-profile.service
journalctl -u tm2119-power-profile.service
```

### Policy configuration

Policy configuration lives in root-owned `/etc/tm2119-power/policy.conf` and is written atomically by the daemon. `TM2119_POLICY_CONFIG` overrides the path for tests. The file uses `key = value` lines; lists are comma-separated. Missing files use defaults; malformed files are reported and the daemon starts with defaults rather than overwriting the file.

| Key | Default | Range / values |
| --- | --- | --- |
| `automatic_policy` | `true` | boolean — master automatic-policy toggle |
| `ac_profile` | `balanced` | `power-saver`, `balanced`, `performance` |
| `battery_profile` | `power-saver` | `power-saver`, `balanced`, `performance` |
| `remember_user_profile` | `false` | boolean |
| `performance_apps` | empty | comma-separated desktop application IDs |
| `low_battery_enabled` | `true` | boolean |
| `low_battery_threshold` | `20` | 0–100 percent |
| `refresh_60hz_battery` | `false` | boolean — opt-in; GNOME blanks the screen briefly during mode switch |
| `brightness_cap_enabled` | `false` | boolean |
| `brightness_cap_percent` | `80` | 1–100 percent |
| `usb_autosuspend_enabled` | `true` | boolean |
| `usb_autosuspend_devices` | `046d:c52f, 05e3:0749` | comma-separated `vendor:product` IDs |
| `usb_autosuspend_exclusions` | empty | comma-separated `vendor:product` IDs |
| `xray_timer_enabled` | `true` | boolean |
| `xray_timer_battery_interval` | `30` | 1–3600 seconds |
| `idle_inhibition_enabled` | `true` | boolean |
| `amdgpu_dpm_enabled` | `false` | boolean — opt-in; forces GPU clocks low in power-saver (can cause desktop/browser lag) |
| `activity_grace_seconds` | `3` | 0–60 seconds |
| `ec_poll_interval_seconds` | `2` | 1–60 seconds |

### Automatic policy and manual selections

With automatic policy enabled, the daemon applies `ac_profile` while on line power and `battery_profile` while on battery unless a higher-precedence rule applies. Manual selections from Fn+K, GNOME Quick Settings, the CLI, or EC-only STNM changes become the base profile for the current power state:

- With `remember_user_profile = false` (default), a manual selection is temporary: it survives a service restart while the power source is unchanged (stored in `/run/tm2119-power/state.json`) and clears on the next AC/battery transition or reboot.
- With `remember_user_profile = true`, a manual selection is persisted as that power state's configured profile.
- Fn+K and CLI selections are recorded even when the selected profile already equals the effective held profile; Quick Settings selecting that same already-effective held profile is a PPD early-return no-op and cannot change the stored base.
- An EC STNM change observed by polling without a handled hotkey event is treated as a manual selection: the daemon sets GNOME/PPD to the matching profile, applies hardware, and shows one OSD.
- A game or performance-app override exit always restores the current base profile, never a stale saved snapshot.
- When a manual change differs from an active override, the daemon writes the new `ActiveProfile` (which releases PPD holds), records the new base, and suppresses re-acquiring the override for the current activity set until activity ends; the next game/app activation can trigger again.
- Unchanged state does not reapply hardware or re-announce OSD messages.

### PPD holds and external programs

AC-only game/performance-app overrides use PPD's `HoldProfile("performance", ..., "tm2119-power-profile")`; power-saver wins when multiple holds exist, and releasing the last hold restores PPD's selected base profile. Holds owned by another application are respected:

- External hold `ActiveProfile` changes are applied and announced once without being recorded as a manual base selection.
- An external `power-saver` hold takes precedence over a game/performance-app `performance` hold.
- Base-profile writes are deferred while external holds exist so the daemon does not release another program's hold.
- When an external hold releases, PPD may briefly restore a stale selected base; the daemon coalesces the signal through one idle reconciliation and applies the pending base/activity profile directly, without applying hardware or OSD for the transient profile.
- The daemon identifies its own holds by `ApplicationId` because PPD does not expose hold cookies in `ActiveProfileHolds`; it tracks its returned cookie for release.

### Low-battery rules

When automatic policy and `low_battery_enabled` are on, on battery, and the battery percentage is at or below `low_battery_threshold` (default 20%), the daemon overrides the profile to `power-saver`.

- The override clears only when AC is connected; unplugging later at or below the threshold re-arms it.
- **Manual choice wins for the rest of the discharge:** an explicit manual selection at or below the threshold is honored until AC has been connected and the laptop is later unplugged at or below the threshold.
- **Game behavior is fixed (not configurable):** while a Steam game is active on battery at or below the threshold, the running profile is left unchanged and the daemon shows one OSD warning through the extension's `ShowWarning(title, body)` method. After the game exits, `power-saver` applies if still at or below the threshold unless the user made a manual choice during that discharge.
- GNOME Settings Daemon's `power-saver-profile-on-low-battery` automation is disabled while installed and restored on uninstall so there are not two competing rules.
- Low-battery warnings and profile transitions are OSD-only; there is no desktop-notification fallback. A missing `ShowWarning` method is logged.

### Master automatic-policy toggle

Turning `automatic_policy` off leaves the current effective profile unchanged, releases the service's automatic holds and inhibitions, stops automatic profile selection, and restores managed side effects (refresh, brightness, USB, xray drop-in, and recorded prior PPD `amdgpu_dpm` state). Fn+K, Quick Settings, CLI `SelectProfile`, and the OSD continue to work. Re-enabling evaluates and applies policy immediately and re-enables configured side effects and `amdgpu_dpm`.

### Activity detection and idle inhibition

- **Steam games:** discovers native and Flatpak Steam scopes under `/sys/fs/cgroup/user.slice/user-*/user@*/app.slice/` with case-insensitive patterns `app-gnome-steam-*.scope` and `app-flatpak-com.valvesoftware.Steam-*.scope`. When no Steam-named scope is present, it falls back to scanning user app-slice scopes/PIDs for `SteamAppId`/`SteamGameId` numeric markers (>0) or command-line `SteamLaunch AppId=`. Steam client/webhelper and Proton system-helper processes (`steam`, `steamwebhelper`, `reaper`, `pressure-vessel`, `proton`, etc.) are excluded. Active app IDs are tracked for status.
- **AC vs battery:** while a game is active on AC, the daemon holds `performance` through PPD. On battery it does not force a profile change and preserves the current base/manual profile. Plugging/unplugging during a game adds/removes the AC hold accordingly. A 3 s configurable grace period keeps the hold across process handoffs and releases it after exit.
- **Performance apps:** configured `performance_apps` are matched by exact desktop app ID against systemd user app-slice scope names (Flatpak scopes `app-flatpak-<id>-*.scope`, GNOME scopes `app-gnome-<desktop-id>-*.scope`, and other app scopes). `.desktop` metadata is used only to resolve IDs (including `X-Flatpak`); `Exec` basenames are never used, so wrappers work and missing desktop files are skipped without failing. A non-empty scope `cgroup.procs` counts as running. An empty list disables scanning and matching. On AC this holds `performance`; on battery it leaves the base/manual profile unchanged.
- **Idle/screensaver inhibition:** while a Steam game is active, the daemon calls logind `Inhibit("idle")` and GNOME SessionManager idle/screensaver actions for the active Steam desktop user. Inhibition is released on game end, automatic-policy disable, and service stop. If neither interface is available, a warning is logged and profile switching continues.
- **Limitations:** only Steam is auto-detected for games (use `performance-apps` for Lutris/Heroic/Bottles and other apps). Activity detection runs only while automatic policy is enabled, and performance-app scanning is skipped when its list is empty.

### Managed side-effect power settings

While automatic policy is enabled, the daemon manages these battery side effects and restores all of them on AC, automatic-policy disable, service stop (SIGTERM/SIGINT), and uninstall. Each runs in isolation: a failure is logged and does not block profile switching. Originals are saved in `/var/lib/tm2119-power/runtime-state.json`.

- **Refresh rate (default off):** runs `gdctl show`/`gdctl show --modes` as the desktop user to discover the built-in panel and a same-resolution 60 Hz mode (for example `2880x1800@60.001` for `2880x1800@90.001`). It is disabled by default because GNOME blanks the screen for 2–3 seconds when switching modes on this panel; enable `refresh_60hz_battery` to opt in. When enabled, on battery it applies that mode with `gdctl set --logical-monitor` preserving scale, transform, position, and primary status; on AC/disable/stop/uninstall it restores the recorded prior mode. Desktop-not-ready failures are logged and retried; missing `gdctl` or no 60 Hz equivalent is skipped without forcing another resolution.
- **Brightness cap (default off):** reads `/sys/class/backlight/*/max_brightness` and `brightness`, capping to `brightness_cap_percent` only when enabled and the current value exceeds the cap. It restores the prior brightness on AC/disable/stop/uninstall only if the current value is still at the cap, so user changes below the cap are not clobbered. When disabled it never touches brightness.
- **USB autosuspend (default on):** matches configured `vendor:product` IDs in `/sys/bus/usb/devices/*` (default Logitech Nano Receiver `046d:c52f` and SD reader `05e3:0749`, including devices behind active hubs) and sets only that device's `power/control=auto` on battery. Hubs (class 09 or parent of child devices), the AV adapter `343c:0000`, excluded IDs, and unlisted devices are never suspended. Original control values are restored on AC/disable/stop/uninstall; exclusions can remove a device from the whitelist.
- **Xray timer (default on, 30 s on battery):** when `xray-failover.timer` exists, writes `/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf` with `OnUnitActiveSec=` cleared and set to `OnUnitActiveSec=30s` (or `xray_timer_battery_interval`), runs `systemctl daemon-reload` and `systemctl try-restart xray-failover.timer`. On AC/disable/stop/uninstall it removes the drop-in and reloads/restarts so the base unit's interval applies again. The base timer file is never modified; an absent timer is skipped and logged. Persisted drop-ins survive base-package updates and remain effective on battery.
- **PPD `amdgpu_dpm` action (opt-in, default off, master-dependent):** disabled by default because PPD's `power-saver` action forces `power_dpm_force_performance_level=low`, pinning the GPU to its lowest clocks and making the 2880x1800 desktop/browser compositing laggy; enable `amdgpu_dpm_enabled` only for measurements or if you accept that trade-off. When enabled through PPD it applies while automatic policy and the action toggle are on; the recorded prior state in `/var/lib/tm2119-power/conflict-state.json` is restored when either is off and reasserted after PPD/package restarts (service startup and PPD name-owner changes). On disable/service stop/uninstall, a forced `low` GPU DPM level is reset to `auto` because PPD's inactive action does not restore it. `amdgpu_panel_power` is never enabled automatically (the connector exposes no `panel_power_savings` on this model).
- **Out of scope:** Wi-Fi powersave, background-app/browser management, and modifying the OLED brightness setting unless the optional cap is enabled.

### Extension settings UI and notifications

`xiaomi-power-osd@mhe10` keeps its existing `ShowProfile` OSD behavior and adds:

- `prefs.js` (GNOME Shell extension preferences) exposing all policy settings: master automatic-policy toggle, AC/battery default profiles, `remember_user_profile`, performance-apps list, low-battery enable/threshold, refresh 60 Hz, brightness cap enable/percent, USB autosuspend enable/whitelist/exclusions, xray timer enable/interval, idle inhibition, `amdgpu_dpm` toggle, activity grace, and EC poll interval, plus live status and manual profile selection. Fixed Steam game AC behavior, fixed manual-wins-until-AC behavior, and fixed warn-then-apply low-battery game behavior are shown as read-only descriptions and are not configurable.
- Changes are validated by the daemon, persisted atomically to `/etc/tm2119-power/policy.conf`, and applied live without restarting the service. Invalid values are rejected with an error reported by the UI and leave active policy/config unchanged.
- A system D-Bus API `org.tm2119.PowerPolicy` at `/org/tm2119/PowerPolicy` with methods `GetPolicy`, `SetPolicy`, `GetStatus`, and `SelectProfile`. Modifying methods authorize the installer's desktop user via the `org.tm2119.power-policy.modify` polkit action and desktop-user-scoped rule (`/etc/polkit-1/rules.d/50-tm2119-power-policy.rules`); root is also authorized. Other local users are rejected without changing policy.
- `ShowWarning(title, body)` uses the same native GNOME Shell OSD path with a warning icon for low-battery warnings. The extension and service use OSD only and emit no desktop notifications; there is no `notify-send` fallback.

### Status output

`tm2119-power-profile status` prints the existing GNOME ActiveProfile, EC STNM, DPTC, and CPU EPP lines, followed by the running policy snapshot (`/run/tm2119-power/state.json`). If the service has not written a snapshot, it reports `Policy state: unavailable (service not running)` and `Side-effect state: unavailable (service not running)`.

```text
GNOME ActiveProfile: balanced
EC STNM: 0x01
DPTC: 0x00
CPU EPP: balance_performance
Policy state: running
Power source: BATTERY
Battery: 19% (discharging)
Automatic policy: enabled
Base profile: balanced
Effective profile: power-saver
Active policy source: low-battery
Low-battery override: active (threshold 20%, rule enabled)
Low-battery warning: not shown
Low-battery manual choice: none
Low-battery pending after game: no
Game activity: inactive
Performance apps: inactive
Idle/screensaver inhibition: inactive (policy enabled)
PPD holds: own=no, external=0
Refresh: active (2880x1800@60.001 from 2880x1800@90.001) (policy enabled)
Brightness cap: inactive (80%, policy disabled)
USB autosuspend: active (8-1.1) (policy enabled)
Xray timer: active (30s) (policy enabled)
amdgpu_dpm: enabled (toggle enabled, prior disabled)
```

The snapshot also includes `policy_state` used across service restarts for temporary manual selections and low-battery exception state; persistent side-effect originals live in `/var/lib/tm2119-power/runtime-state.json`.

### Event-driven synchronization

The daemon runs a GLib main loop with Python D-Bus bindings:

- Subscribes to PPD `PropertiesChanged` (`ActiveProfile`, `ActiveProfileHolds`, `ActionsInfo`) and PPD `NameOwnerChanged` for restart reconciliation.
- Enumerates UPower devices once and subscribes to the line-power `Online` property and `DisplayDevice` battery percentage/state changes.
- Watches the ACPI generic-netlink group for Xiaomi WMI event `0x16`; hotkey handling polls EC STNM at 50 ms for a bounded 2 s window after EVFN and ignores spurious events without an STNM change.
- Keeps a 2 s (configurable) EC STNM fallback poll for EC-only changes; unchanged state produces no profile application or OSD.
- Coalesces all PPD/UPower event notifications through a single GLib idle reconciliation, suppressing duplicate self-originated notifications.
- Installs SIGTERM/SIGINT handlers that release PPD holds and inhibitions and restore managed side effects before exit.
- If D-Bus/GLib or a listener is unavailable, logs the failure and falls back to a low-frequency poll so the service still starts and applies policy.

## Conflict migration, updates, and uninstall

- **falcond:** if `falcond.service` exists, its prior enabled/active state is recorded once in `/var/lib/tm2119-power/conflict-state.json`, then the unit is stopped, disabled, and masked (`/etc/systemd/system/falcond.service -> /dev/null`) without deleting package files. The TM2119 service provides game profile switching and idle/screensaver inhibition. Missing falcond is not an error.
- **auto-power-profile:** when `auto-power-profile@dmy3k.github.io` is present, supported settings (`ac`, `bat`, `remember-user-profile`, `performance-apps`) are migrated into a new TM2119 policy config only if none exists; an existing policy config is never overwritten. Non-default `performance-apps-ac`/`performance-apps-bat` values are reported as ignored (fixed AC performance / unchanged battery behavior). The removed `weak-adapter-protection` setting, if enabled, is reported as not migrated and never activated. The old extension is disabled on install/reinstall while remaining installed; its original enabled state is recorded once.
- **GSD low-battery:** the desktop user's `power-saver-profile-on-low-battery` value is recorded once, set false while installed, and restored on uninstall.
- **PPD `amdgpu_dpm`:** original support/enabled state is recorded once; after the patched PPD is running, the action is enabled only when supported and when automatic policy and `amdgpu_dpm_enabled` are on (default off). `amdgpu_panel_power` is never enabled without `panel_power_savings`.
- **Update/upgrade resilience:** re-running `install.sh` preserves `/etc/tm2119-power/policy.conf` and the recorded conflict/action originals. Masks live in `/etc/systemd/system`, xray drop-ins in `/etc/systemd/system/xray-failover.timer.d`, runtime state in `/var/lib/tm2119-power`, and the DKMS source at `/usr/src/tm2119_acpi_call-1.2.2`. Service start and PPD restarts reconcile `amdgpu_dpm` and refresh/brightness/USB/xray state; a base `xray-failover.timer` update still receives the battery drop-in. Reinstall re-applies the falcond mask and disables conflicting automation without overwriting originals, keeps or reuses the managed `acpi_call` provider, and tolerates already-absent legacy modules. For RADV, a re-provisioned fixed driver is verified per installed architecture path and its hash recorded in `/var/lib/tm2119-power/fixed-radv.manifest`; a future driver hash that is neither recorded fixed nor dynamically proven fixed is treated as unverified and fails loudly rather than being silently overwritten. Legacy payload/backup/manifest/override artifacts are retired only after every installed path is verified upstream-fixed; if any path remains unfixed or cleanup fails, the recovery state is preserved for retry.
- **Uninstall:** `uninstall.sh` stops the service (triggering SIGTERM cleanup), then the migration helper restores recorded falcond/auto-power-profile/GSD/`amdgpu_dpm` states and restores active refresh/brightness/USB/xray side effects directly from `/var/lib/tm2119-power/runtime-state.json` even when the service is already stopped. It removes only the utility's DKMS registration (`tm2119_acpi_call/1.2.2`), its source/build artifacts, `/usr/local/bin/tm2119-acpi-provision`, every recorded legacy `acpi_call.ko` path, and the fallback copy, leaving any reused provider's module files intact. It removes the policy config, runtime/conflict state, desktop-user file, OSD prefs/extension, D-Bus/polkit files, and xray drop-in only after all recorded restorations succeed. Fixed distribution RADV drivers are left installed and untouched, and no old pre-fix backup is restored over them; legacy custom-patched paths are rolled back by hash only when not fixed, and legacy payload/backup/manifest/override files are retired only after supported cleanup succeeds. If any conflict, side-effect, GSD, PPD action, RADV restoration, or DKMS/legacy module cleanup fails, it reports the failure, exits non-zero, and preserves the saved state, recorded module paths, bundled source, helpers, and RADV recovery state for retry, while configfs `aml`/table cleanup still runs when safe.

## Uninstallation

```sh
cd tm2119-power-control && ./uninstall.sh
```

This disables and removes the TM2119 service, CLI, provisioning helper, runtime ACPI assets, the utility's DKMS registration and `/usr/src/tm2119_acpi_call-1.2.2` source, recorded legacy `acpi_call.ko` paths and fallback copy, boot module configuration, OSD extension and its prefs/polkit/D-Bus integration, and the xray battery drop-in, restoring recorded conflict states and managed side effects first (including when the service was already stopped). It removes the custom PPD binary and systemd override, then restarts the distribution's stock `power-profiles-daemon`. Verified upstream-fixed distribution RADV drivers are left installed and untouched, and no old pre-fix backup is restored over them. Legacy custom-patched drivers are rolled back by hash (`tm2119-cu-fix restore`) only when they are not fixed; every architecture path is handled independently. Legacy payloads, backups, manifest state, and old Vulkan override files (`/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, and `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json`) are removed only after supported cleanup succeeds. If stock state cannot be verified for a legacy path, or DKMS/module cleanup fails, the uninstaller reports the failure, exits non-zero, and preserves the recovery state for retry; distribution RADV packages are never uninstalled.

## Architecture

### Xiaomi firmware path

The runtime SSDT exposes a narrow wrapper around the firmware's **HAC1** AC profile table. `\APPL` selects the EC `STNM` mode and submits the correctly padded `SVRF` / ALIB `0x0C` payload. After every transition the service verifies **`\DPTC=0`**, preventing the broken dynamic thermal-query path from reaching the malformed `SVRP` buffer and its associated errors or unsafe thermal limit.

Only `tm2119-power-profile.service` writes the HAC1/EC path automatically; the CLI `apply` command remains an explicit root maintenance escape hatch outside automatic policy.

### Python modules

- `power/tm2119_power/config.py`: policy defaults, file parsing/validation, atomic persistence.
- `policy.py`: pure `PolicyEngine` state machine for power source, manual selections, AC-only activity overrides, low-battery rules, external holds, and master toggle.
- `adapters.py`: fakeable PPD and UPower D-Bus clients (property writes via `org.freedesktop.DBus.Properties.Set`, holds, `SetActionEnabled`, signal parsing, power-state derivation).
- `activity.py`: Steam scope/marker scanning, grace tracker, performance-app detection.
- `inhibit.py`: logind idle and GNOME SessionManager idle/screensaver inhibition.
- `side_effects.py`: refresh, brightness, USB, xray timer, and PPD action controllers with saved-state restoration.
- `daemon.py` / `daemon_runtime.py`: event-driven orchestration, coalesced idle reconciliation, ACPI netlink and 50 ms hotkey waits, SIGTERM/SIGINT cleanup, GLib main loop.
- `dbus_api.py`: `org.tm2119.PowerPolicy` service with validation and polkit authorization.
- `migration.py`: installer/uninstaller conflict migration and restoration helper.
- `scripts/tm2119-acpi-provision.sh`: root service-start helper for scoped `acpi_call` recovery (installed as `/usr/local/bin/tm2119-acpi-provision`).
- `system.py` / `cli.py`: hardware/ACPI/OSD backend, status formatting, CLI entry point.

### Hotkey and GNOME synchronization

The root Python service joins the ACPI generic-netlink multicast group and accepts Xiaomi WMI notification `0x16`. It reads `\_SB.PCI0.WMID.EVFN`, then polls EC STNM at 50 ms for a bounded 2 s window until it actually changes (since `_Q24`'s HPTC path updates STNM after a ~500 ms firmware delay) before recording the manual selection, applying the safe HAC1 route, updating GNOME/PPD, and showing one OSD. An Fn+K event with no STNM change is ignored rather than re-announcing the current profile. GNOME ActiveProfile changes take the reverse path; EC-only changes are detected by the 2 s fallback poll and treated as manual selections. If generic netlink is unavailable, the service warns and continues using EC polling.

### PPD compatibility

The included patch is against PPD commit `1a151ccd8bb42c050960f65ca3dee31effde6b36`. It skips per-policy boost writes because this firmware rejects both the global and per-policy boost switches, and it disables the generic `platform_profile` driver on this model; boost and the firmware profile are owned by the EC/HAC1 path instead. It must remain applied with those restrictions.

PPD 0.30 exposes a read/write `ActiveProfile` D-Bus property (no `SetActiveProfile` method), `HoldProfile`/`ReleaseProfile`, and the patched `SetActionEnabled` method used for `amdgpu_dpm`. The daemon writes `ActiveProfile` via `org.freedesktop.DBus.Properties.Set` and models PPD's no-op when the requested profile equals the effective profile.

### Rembrandt RADV correction

On the affected TM2119, Rembrandt reports six active CUs in SE0/SA0 and an empty SA1. Mesa's generic GFX10.3 pixel-shader heuristic interpreted that topology as asymmetric and returned a two-CU mask, restricting pixel shaders to one of three WGPs. The patch returns the full CU mask when an SE/SA slot is empty; it preserves the original heuristic when all populated arrays are genuinely asymmetric.

Validation through the unmodified Valheim capture harness showed repeatable default-present improvement from **22.297 FPS / 7.176 W GFX** to **44.948 and 44.962 FPS / 14.599 and 15.343 W GFX**. SQTT wave-cycle attribution changed from **97.46% / 1.27% / 1.26%** across WGP0/1/2 to **33.32% / 33.34% / 33.34%**. Immediate presentation measured **50.722 FPS** by elapsed time. These are sustained main-menu results, not a claim of identical playable-world Windows parity or a raw harness GREEN verdict.

Upstream Mesa commit `8d62ae46` fixed the empty-SA calculation (included in Mesa 26.3.2 and later); the correction changes no firmware, ACPI, SMU, kernel, clock-gating, or power-limit state. The installer now provisions fixed distribution RADV drivers instead of applying the historical custom build. On Nobara/Fedora it resolves a conflicting provider such as `mesa-vulkan-drivers-git-freeworld` to a fixed package such as `mesa-vulkan-drivers-git`; on Arch, Debian, and Ubuntu it upgrades/provisions the owning fixed driver package for every installed architecture. Candidate packages are downloaded and extracted to a temporary sandbox first: the extracted 64-bit driver is loaded via a temporary `VK_DRIVER_FILES` ICD and must report `min_good_cu_per_sa` equal to the populated SA CU count (6 on TM2119 Rembrandt; old/unfixed is 2), and the matching i686/32-bit candidate must have the same build/version identity and contain the 32-bit driver. Missing or unfixed candidates are rejected with guidance and the current driver/legacy recovery state is left unchanged; no Mesa source build fallback is used.

Each installed driver path is classified independently. Verified upstream-fixed hashes (SHA-256) are recorded per path in `/var/lib/tm2119-power/fixed-radv.manifest`; the 64-bit path can also be proven fixed by live `vulkaninfo` evidence, while the 32-bit path relies on its recorded verified hash because `vulkaninfo` is only available as a 64-bit binary on this toolchain. Legacy custom-patched drivers are recognized by hash only while migration is pending. `tm2119-cu-fix check` reports fixed paths healthy without requiring a custom payload, reports legacy patched builds healthy while their payload matches, and fails when the affected topology has any unfixed/unverified path or missing required payload. `tm2119-cu-fix fix` leaves verified fixed paths untouched, still installs a legacy payload only for a path whose migration is incomplete, and exits non-zero if any installed path remains unfixed/unverified or skipped. `tm2119-cu-fix restore` leaves verified fixed drivers untouched even when an old pre-fix backup exists, and applies hash-verified legacy rollback semantics per remaining legacy path (equal to backup = stock in place; matching current or recorded patched payload with differing backup = rollback verified by hash; missing payload or unknown hash = explicit failure, never a claim of stock). Old installs without a legacy manifest are handled by classifying each path from its recorded fixed hash or legacy payload/backup hash.

Legacy custom payloads, pre-fix stock backups (64-bit `libvulkan_radeon.so.stock`, 32-bit `libvulkan_radeon.so.stock.i686`), legacy `tm2119-cu-fix.manifest` state, and old Vulkan override files (`/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json`) are retired only after every installed driver path is verified upstream-fixed. Partial fixed/legacy states defer shared retirement and preserve recovery state; cleanup failures are reported and keep the state needed for retry. Supported commands are `tm2119-cu-fix check`, `tm2119-cu-fix fix`, `tm2119-cu-fix restore`, and `tm2119-cu-fix retire-legacy`.

### Power measurements

`scripts/measure-power.sh [duration_seconds] [sample_interval_seconds]` samples idle battery `power_now`, GPU hwmon PPT (`power1_input`/`power1_average`), `pp_dpm_sclk`, DPM level, display refresh, brightness, and the daemon's CPU percentage over a repeatable window (default 30 s):

```sh
scripts/measure-power.sh 30 1
```

Use it before/after enabling policy features and under controlled toggles to prove the achievable idle floor without fabricating savings.

### Native OSD and settings

The `xiaomi-power-osd@mhe10` extension exports `org.tm2119.PowerProfile.ShowProfile(profile, source)` and `ShowWarning(title, body)` on the GNOME Shell session bus. It uses `osdWindowManager.showOne()` on newer Shell releases and `osdWindowManager.show()` on GNOME 45–48. `prefs.js` talks only to the daemon's system D-Bus API; it never writes root-owned files directly.

## License

GPL-3.0-or-later. The bundled `acpi_call` source retains its original copyright and license; see `acpi-call/acpi_call.c` and `LICENSE`.
