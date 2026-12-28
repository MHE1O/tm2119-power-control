# Troubleshooting

Start with the service journal and status output:

```sh
systemctl status tm2119-power-profile.service
journalctl -u tm2119-power-profile.service -b
tm2119-power-profile status
```

For installation and update steps, see [`installation.md`](installation.md).
For installed paths and state files, see
[`../architecture/install-and-state.md`](../architecture/install-and-state.md).

## ACPI / `acpi_call`

`tm2119-power-profile.service` runs `/usr/local/bin/tm2119-acpi-provision` before
the RADV check and the daemon. It accepts an existing `/proc/acpi/call` or a
successful `modprobe acpi_call`, otherwise builds only `tm2119_acpi_call/1.2.2` for
the running kernel (`dkms build -m tm2119_acpi_call -v 1.2.2 -k $(uname -r)`) or
compiles `/usr/src/tm2119_acpi_call-1.2.2/` directly against
`/lib/modules/$(uname -r)/build` into
`/run/tm2119-power/acpi-call/$(uname -r)`. It never invokes a package manager.

- **Missing headers:** the journal names `/lib/modules/$(uname -r)/build`. Install
  matching kernel headers and the distribution's kernel-header meta-package, then
  run `sudo /usr/local/bin/tm2119-acpi-provision` or restart the service.
- **Secure Boot / MOK rejection:** the journal reports a signature/MOK failure
  (distinct from missing headers) and prints
  `sudo mokutil --import /var/lib/dkms/mok.pub`. Enroll the key with `mokutil` during
  the next reboot; the service retries loading automatically after enrollment.
- **Missing module:** run `sudo /usr/local/bin/tm2119-acpi-provision` and inspect the
  journal. Kernel updates normally rebuild the module through DKMS without a manual
  build or `./install.sh` rerun.
- **Repeated hotkey warnings:** an Fn+K event without an STNM change within the 2 s
  window is ignored by design; see
  [`../architecture/firmware-hotkey-ppd.md`](../architecture/firmware-hotkey-ppd.md).

## RADV driver provisioning

`tm2119-cu-fix check` reports per-path health; `tm2119-cu-fix fix` refreshes
verified fixed-driver hashes in `/var/lib/tm2119-power/fixed-radv.manifest` and
fails loudly if an installed path is unfixed/unverified, its legacy payload is
missing, or the manifest cannot be written; `tm2119-cu-fix restore` is read-only and
only rolls back hash-verified legacy drivers; and `tm2119-cu-fix retire-legacy`
removes legacy artifacts only after every installed path is verified upstream-fixed.

- **Mesa update replaced both drivers:** service start runs the non-fatal
  `tm2119-cu-fix fix` hook and self-heals the recorded hashes without rerunning
  `./install.sh` when the 64-bit live probe passes and the 32-bit driver is an
  unmodified package-owned file from the same package build/source (RPM
  name+EVR+`SOURCERPM` and file digests, Debian source/binary identity with
  `dpkg --verify`, or pacman version/build date with `pacman -Qkk`). Missing,
  mismatched, or modified package metadata fails closed.
- **Unfixed or unverifiable driver after a Mesa update:** re-run `./install.sh`. The
  installer sandbox-verifies fixed distribution candidates for every installed
  architecture and fails with guidance when none is available; it does not build
  Mesa from source.
- **Service starts but the journal reports a RADV failure:** the power-policy daemon
  is intentionally not blocked by RADV verification failure. Check the journal for
  the unhealthy path or missing payload reported by `tm2119-cu-fix fix`, confirm with
  `tm2119-cu-fix check` (still exits non-zero), then re-run `./install.sh` or fix the
  package metadata/payload.
- **Legacy payload or backup cleanup failed:** the recovery state is preserved for
  retry; fix the filesystem/permission problem and re-run `./install.sh` or
  `tm2119-cu-fix retire-legacy`. Details are in
  [`../architecture/radv-cu-fix.md`](../architecture/radv-cu-fix.md).

## PPD, holds, and policy state

- **`PPD unavailable` / `refresh failed` warnings:** PPD may be restarting or absent.
  The daemon logs the failure, keeps the last known state, and reconciles when PPD
  returns; if it persists, check `systemctl status power-profiles-daemon.service`.
- **External PPD holds:** holds owned by another program are respected; the daemon
  defers base-profile writes while external holds exist and reconciles when they
  release. See [`usage.md`](usage.md#ppd-holds-and-external-programs).
- **Status says `unavailable (service not running)`:** the service has not started or
  has not written `/run/tm2119-power/state.json`; check the journal and service state.
- **Manual selection not persisted after unplug/reboot:** with default
  `remember_user_profile = false`, manual selections are temporary; set
  `remember_user_profile = true` to persist the configured AC/battery profile.
- **A policy change was rejected:** values are validated before persistence; check the
  range/type in [`configuration.md`](configuration.md). The active policy remains
  unchanged on invalid input.

## Side effects and OSD

- **Side effects show `pending`:** a side-effect operation failed and will be retried;
  the journal contains the failure (for example desktop not ready for `gdctl`, a
  missing USB device, or a `systemctl` timeout). Originals stay in
  `/var/lib/tm2119-power/runtime-state.json` until restoration succeeds.
- **No OSD or warning:** verify the `xiaomi-power-osd@mhe10` extension is installed and
  enabled for the desktop user. If the running Shell could not enable a newly copied
  extension, installation warns that a logout/login is needed. Profile switching
  continues without the OSD; a missing `ShowWarning` is logged. There is no desktop
  notification fallback.
- **Display refresh or brightness changed unexpectedly:** the refresh 60 Hz and
  brightness-cap side effects are opt-in and default off. Check the relevant
  `*_enabled` setting and the journal; on AC/disable/stop/uninstall the daemon restores
  the saved prior state.

## Top-bar indicator, popup, and UI reload

- **No top-bar icon after an update:** the running GNOME Shell caches extension
  modules and schema metadata. If `scripts/install-power-osd.sh` reports that
  `GetUiVersion` is missing/stale or `GetFocusedWindowState` is not loaded, log out
  and back in before judging the update. Confirm the extension is installed and
  `ACTIVE` with `gnome-extensions info xiaomi-power-osd@mhe10`; verify the session
  D-Bus probe with
  `gdbus call --session --dest org.gnome.Shell --object-path /org/tm2119/PowerProfile --method org.tm2119.PowerProfile.GetUiVersion`
  (expected `('2',)`). If the icon or popup fails while the Shell is active, the
  installer compiles `schemas/gschemas.compiled` in a staging directory and keeps
  the previous extension on copy/compile/swap failure; check the installer output
  and re-run `./install.sh`. A missing policy daemon does not remove the icon: it
  stays with a warning icon and the popup shows the status error.
- **Popup shows an inline error or switches are disabled:** check
  `systemctl status tm2119-power-profile.service` and the journal. The popup reads
  and writes only through system D-Bus `org.tm2119.PowerPolicy`; if the service or
  `org.tm2119.power-policy.modify` rule is unavailable, actions are rejected
  (`AuthorizationDenied`) or status is unavailable and switches are disabled rather
  than guessing values. After fixing the service/polkit rule, press **Refresh** or
  reopen the popup; the error clears on the next successful refresh.
- **Indicator is in the wrong top-bar area or position:** open the extension
  preferences (**All settings** or `gnome-extensions prefs xiaomi-power-osd@mhe10`)
  and change **Appearance → Panel box** (`left`/`center`/`right`) or **Position in
  box** (0–50). Unknown stored boxes fall back to `right` and out-of-range
  positions are clamped. Placement is stored in the extension-local GSettings
  schema (`org.gnome.shell.extensions.xiaomi-power-osd`) under the desktop user's
  dconf and survives reinstall/restart; changing it repositions the indicator
  without a Shell restart. If the panel role already exists or adding the button
  fails, the extension logs a warning and retries once after the close delay
  instead of crashing the OSD/sensor extension.
- **Scaling switch changes nothing or HDR changes unexpectedly:** the popup switch
  only saves `game_disable_fractional_scaling`; it never runs `gdctl` or writes
  `monitors.xml` itself. Display changes and HDR/color-mode/RGB-range preservation
  are daemon-owned. Check the `Fullscreen scaling`/`Optimizulina` lines in
  `tm2119-power-profile status` and the scaling guidance below.

## Fullscreen scaling and native-scaling trial

`game_disable_fractional_scaling` is opt-in and off by default. On this laptop it is
currently enabled and persisted in `/etc/tm2119-power/policy.conf`, so a qualifying
fullscreen launch applies automatically without toggling mid-game. When debugging it,
check the `Optimizulina` and `Fullscreen scaling` lines from
`tm2119-power-profile status` and the service journal.

- **Scale does not change to 1:** confirm automatic policy and
  `game_disable_fractional_scaling` are enabled, a focused fullscreen Optimizulina
  game is reported (`Optimizulina: active, fullscreen`), the display has a single
  built-in logical monitor, and the current scale is fractional. Multi-monitor
  layouts, integer scales, windowed/unfocused games, and non-game fullscreen windows
  intentionally leave scaling unchanged. If an external monitor was unplugged while
  the game stayed focused and fullscreen, the daemon re-checks the layout within a
  bounded interval (default 2 s) and applies scale 1 without another event. If you
  changed the built-in scale manually earlier in that fullscreen session (including
  on a multi-monitor layout), the daemon keeps your scale and reports `overridden`.
- **Scale stays at 1 or was not restored:** the journal logs restore failures and
  retries (`Fullscreen scaling: pending ... [retry pending]`). If you changed the
  scale manually during the game, the daemon deliberately does not overwrite it and
  clears the saved state. A stopped service restores from saved
  `fullscreen_scaling` state on the next start; uninstall restores it directly. If a
  restoration fails, uninstall exits non-zero and keeps the saved state for retry.
  Because display changes are non-persistent, logout/reboot is the final display
  fallback.
- **`Fullscreen scaling: overridden`:** this is the manual-change latch for the
  current fullscreen session; lose fullscreen or toggle the switch off to clear it.
  It also applies when the switch is enabled but scale `1` was not applied yet
  (integer starting scale or multi-monitor layout), so an earlier manual scale change
  is not overwritten by a later layout re-check. If runtime-state persistence fails,
  the status also stays pending with an error until the store recovers or the session
  ends; the manual scale is still not overwritten.
- **HDR or color mode / RGB range changes:** display writes read the current layout
  with `gdctl show -p` and re-emit every monitor's `color-mode` (for example `bt2100`
  HDR) and `rgb-range` on fullscreen-scaling and 60 Hz refresh apply/restore. If you
  change HDR/color mode or RGB range manually during a fullscreen session, the
  restore write re-reads and keeps that current value instead of restoring a stale
  one; such a change is not treated as a scale override.
- **Sensor unavailable diagnostics:** the extension must be installed and enabled with
  `GetFocusedWindowState` (re-copying the extension while Shell is running may need a
  logout/login). Without the extension the daemon falls back to X11/EWMH under the
  desktop user's `DISPLAY`/Xauthority; if neither source answers it logs a diagnostic
  and does not change scaling while profile switching continues.

### Native `xwayland-native-scaling` trial (user-approved, logout required)

This optional trial can remove compositor overhead for XWayland titles without
changing the display scale. It is **not** run by the installer, tests, or docs work;
perform it yourself during an explicitly approved session. The fullscreen scaling
toggle remains the fallback either way.

1. Save the current value: `gsettings get org.gnome.mutter experimental-features`.
2. Add `xwayland-native-scaling` to the existing list, for example:
   `gsettings set org.gnome.mutter experimental-features "['xwayland-native-scaling']"`
   (keep any features already listed; add `scale-monitor-framebuffer` if needed).
3. Log out and back in, launch a fullscreen game, and compare sharpness and
   performance (for example with the fullscreen scaling toggle off, then on).
4. Revert by restoring the saved value with `gsettings set org.gnome.mutter
   experimental-features "<saved value>"`, then log out and back in.

If the trial causes rendering or input problems, revert immediately and log out/in;
rolling back the feature code is the normal revert plus reinstall/uninstall flow. See
[`../architecture/optimizulina.md`](../architecture/optimizulina.md#native-scaling-trial-and-rollback).

## dmem-priority and game detection

- Both the power daemon and `dmem-priority` use the same Optimizulina game set and
  reload `EXTRA_GAME_GLOBS` and `DETECT_WINE_PROTON` from `/etc/dmem-priority.conf`
  when the file changes (`PROTECT_MIB` is dmem-only). `DETECT_WINE_PROTON=0` disables
  Wine/Proton process detection for all reactions; launcher globs and Steam markers
  still apply.
- ProtonFixes, Steam client/helper, and DSH scopes are not games and are not
  protected; stale game protection for the dmem VRAM region is cleared at startup and
  when a scope leaves the game set. Logs report cleared stale protection.
- `dmem-priority` remains an independent service with its own unit, config, and
  installer; root power-control install/uninstall never manages it. Redeploying it
  requires explicit consent and carries the reboot caveat; see
  [`../operations/dmem-game-vram-priority.md`](../operations/dmem-game-vram-priority.md).

## Conflict and uninstall failures

If `uninstall.sh` reports a restoration or cleanup failure, it exits non-zero and
preserves the saved state, policy config, recorded module paths, bundled source,
helpers, and RADV recovery state for retry. Fix the reported problem and re-run
`./uninstall.sh`; the cleanup is idempotent and tolerates already-absent items.
Details are in
[`../architecture/install-and-state.md`](../architecture/install-and-state.md) and
[`../maintenance/rollout-and-rollback.md`](../maintenance/rollout-and-rollback.md).

## Logs and health checks

```sh
systemctl status tm2119-power-profile.service power-profiles-daemon.service
journalctl -u tm2119-power-profile.service -b --no-pager
tm2119-power-profile status
powerprofilesctl get
tm2119-cu-fix check
```

`tm2119-power-profile status` prints GNOME ActiveProfile, EC STNM, DPTC, CPU EPP, and
the policy snapshot; see [`usage.md`](usage.md#status-output).
