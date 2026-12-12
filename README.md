# TM2119 Power Control

Native Linux power-profile control for the **Xiaomi Book Pro 14 2022 (TM2119 / XMCC2119)** with a Ryzen 6000 Rembrandt APU.

It connects Xiaomi's firmware profile table to GNOME: **Fn+K**, GNOME Quick Settings, hardware power limits, CPU energy-performance preference, and a native GNOME Shell OSD stay synchronized in both directions.

> **Model-specific software:** use only on TM2119 / XMCC2119. The ACPI methods and profile values are not generic Xiaomi laptop controls.

## Features

- **Eco / Power Saver:** 20 W slow PPT, 35 W fast PPT, `power` EPP.
- **Balanced:** 48 W slow PPT, 60 W fast PPT, `balance_performance` EPP (`balance_power` on battery).
- **Turbo / Performance:** 54 W slow PPT, 65 W fast PPT, `performance` EPP.
- Fn+K cycling through Xiaomi WMI event `0x16`, with EC state polling as fallback.
- Two-way synchronization with `power-profiles-daemon` and GNOME Quick Settings.
- Native GNOME Shell OSD on GNOME **45, 46, 47, 48, 49, and 50**—no notification daemon required.
- Automatic dependencies, patched PPD build, `acpi_call` setup, CLI, systemd service, and user extension installation.
- A minimal, source-verified Mesa RADV correction for Rembrandt systems whose empty second shader array incorrectly restricts pixel shaders to two of six CUs. Without it, GPU-bound games run at roughly half their normal frame rate. Both the 64-bit and the 32-bit RADV builds are corrected, because 32-bit game executables (for example Black Mesa's `bms.exe`) load the i686 driver.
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

1. Installs ACPI, Python, PPD, compiler, and current-kernel header dependencies.
2. Compiles `acpi/tm2119-runtime.dsl` with `iasl` into `.build/tm2119-runtime.aml` (the gitignored build directory, so installing never modifies tracked files) and installs the resulting AML from there.
3. Builds the pinned, TM2119-patched `power-profiles-daemon` and installs its systemd override.
4. Downloads checksum-verified Mesa 26.2.6, applies only the Rembrandt empty-shader-array correction, and builds RADV without the other graphics drivers. On Fedora/Nobara the multilib toolchain is used to build the i686 driver from the same patched source.
5. Installs `tm2119-cu-fix`, backs up the distribution RADV libraries (64-bit and, when available, 32-bit), and atomically installs the corrected drivers at the distribution paths so Steam and pressure-vessel use them without environment overrides.
6. Uses an existing `acpi_call` module or builds the bundled GPL source against the running kernel.
7. Installs and enables the root synchronization service, `/usr/local/bin/tm2119-power-profile`, and a service hook that reapplies the RADV correction after distribution Mesa updates.
8. Installs and enables the OSD extension for `$SUDO_USER` (or the user reported by `logname`).

An internet connection is required for package installation and the pinned PPD and Mesa source downloads. Secure Boot may require signing the locally built `acpi_call` module; use your distribution's module-signing process if unsigned module loading is blocked.

Restart games and other running Vulkan applications after installation. No custom Vulkan ICD, `VK_ICD_FILENAMES`, login-cycle, or desktop environment change is required.

After a kernel update, rerun `./install.sh` if `acpi_call` is unavailable for the new kernel. To build the RADV correction without installing it, run `scripts/build-install-radv-rembrandt.sh --build-only`; `DESTDIR=/path/to/stage` stages an installation without root privileges. Set `TM2119_MESA_SOURCE` and `TM2119_MESA_BUILD` to build from a different Mesa source tree or build directory, and `TM2119_MESA_BUILD_I686` to relocate the 32-bit build directory. The test suite additionally uses the test-only overrides `TM2119_MESA_ARCHIVE`, `TM2119_MESA_ARCHIVE_SHA256`, and `TM2119_RADV_DRIVER_PATHS` (colon-separated driver scan list for `tm2119-cu-fix`) to point builds and driver scans at sandbox fixtures; they are not needed for normal installs.

## Usage

Use **Fn+K**, GNOME Quick Settings, or:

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

### Power management integration

`power-profiles-daemon` owns the CPU side of each profile: it sets the `amd-pstate` governor and EPP, and it chooses `balance_power` instead of `balance_performance` while on battery. The TM2119 service owns the Xiaomi firmware side and applies the matching HAC1/EC profile. Selecting **Power Saver (Eco)** therefore applies both the manufacturer's low-power firmware table and the distribution/GNOME power-saver policy.

The service does not override a valid EPP that PPD already selected, so PPD's battery-aware choice is preserved. The generic kernel `platform_profile` driver is intentionally disabled in the PPD build: on this model it takes the broken `GSAC`/`SSAC=3` firmware path, while HAC1 is the safe route. CPU boost is left to the EC profile because this firmware rejects the Linux boost switches.

Do not enable `tlp`, `tuned`, `auto-cpufreq`, or `system76-power` alongside PPD; its systemd unit conflicts with them by design. A separate TDP tool may remain installed, but avoid letting it and PPD both own the CPU boost switch.

### Rembrandt CU diagnostic and rollback

```sh
tm2119-cu-fix check       # 0 = every affected driver is patched (or unaffected); 1 = any affected driver is unpatched, its payload is missing, or a configured driver was not found
sudo tm2119-cu-fix fix    # back up stock RADV and install the correction; exits non-zero if any affected driver is skipped
sudo tm2119-cu-fix restore # roll back to the latest backed-up stock RADV, verified by hash
```

The checker reads the RADV topology reported by `vulkaninfo` and looks for AMD `0x1002:0x1681`, two shader arrays per SE, and an empty `SE0/SA1`. It checks every installed RADV driver: `/usr/lib64/libvulkan_radeon.so` on Fedora/RHEL, `/usr/lib/libvulkan_radeon.so` on Arch (and the i686 driver on multilib systems), and `/usr/lib/x86_64-linux-gnu/libvulkan_radeon.so` on Ubuntu/Debian. Stock backups live in `/var/lib/tm2119-power/backup/` (`libvulkan_radeon.so.stock` for 64-bit, `libvulkan_radeon.so.stock.i686` for 32-bit); a distro update is backed up before the patched payload is reapplied. `tm2119-power-profile.service` runs the repair automatically whenever the service starts.

All three commands report per-driver status. `fix` processes every driver and exits non-zero when any affected driver was skipped — for example because its patched payload is missing — even if the other drivers were patched successfully; the service therefore fails to start loudly, naming the missing payload, instead of silently running with an unpatched driver. To recover, rebuild and install the payloads, then reapply the correction:

```sh
sudo scripts/build-install-radv-rembrandt.sh
sudo tm2119-cu-fix fix
```

`restore` decides purely by hash: a driver matching its stock backup is already stock; a driver matching the patched payload is rolled back from the (differing) backup and verified; and if the patched payload is missing while the driver does not match the backup, restore fails stating that stock state cannot be verified rather than claiming no rollback is needed. Rebuild the payload as above before uninstalling in that situation so the rollback can be verified.

The 32-bit driver is built automatically when the multilib development files are present. Pass `--no-i686` or set `TM2119_BUILD_I686=0` to skip it intentionally; a stale i686 payload from an earlier build is then removed, so `check` reports the 32-bit driver honestly instead of pairing it with a different Mesa version than the 64-bit payload. If a 32-bit build is attempted but fails, the previous payload is kept only with a loud version-mismatch warning. Without a 32-bit payload, 32-bit games keep using the unpatched stock driver.

## Uninstallation

```sh
cd tm2119-power-control && ./uninstall.sh
```

This disables and removes the TM2119 service, CLI, runtime ACPI assets, boot module configuration, and OSD extension. It removes the custom PPD binary and systemd override, then restarts the distribution's stock `power-profiles-daemon`. Before removing the RADV payload and repair hook, it restores the latest stock driver from the backup, verified by hash (`tm2119-cu-fix restore`). If the patched payload is missing and the installed driver does not match the backup, stock state cannot be verified: the uninstaller warns and continues rather than claiming the stock driver is in place. Rebuild the payload first (`sudo scripts/build-install-radv-rembrandt.sh`, then `sudo tm2119-cu-fix fix`) so the rollback can be verified. Distribution packages are left installed.

## Architecture

### Xiaomi firmware path

The runtime SSDT exposes a narrow wrapper around the firmware's **HAC1** AC profile table. `\APPL` selects the EC `STNM` mode and submits the correctly padded `SVRF` / ALIB `0x0C` payload. After every transition the service verifies **`\DPTC=0`**, preventing the broken dynamic thermal-query path from reaching the malformed `SVRP` buffer and its associated errors or unsafe thermal limit.

### Hotkey and GNOME synchronization

A root Python service joins the ACPI generic-netlink multicast group and accepts Xiaomi WMI notification `0x16`. It reads `\_SB.PCI0.WMID.EVFN`, then polls EC STNM until it actually changes (bounded wait, since `_Q24`'s HPTC path updates STNM after a ~500 ms firmware delay) before reapplying the safe HAC1 route and updating GNOME through `powerprofilesctl`; an Fn+K event with no STNM change is ignored rather than re-announcing the current profile. GNOME ActiveProfile changes take the reverse path. If generic netlink is unavailable, the service polls EC STNM instead.

### PPD compatibility

The included patch is against PPD commit `1a151ccd8bb42c050960f65ca3dee31effde6b36`. It skips per-policy boost writes because this firmware rejects both the global and per-policy boost switches, and it disables the generic `platform_profile` driver on this model; boost and the firmware profile are owned by the EC/HAC1 path instead.

### Rembrandt RADV correction

On the affected TM2119, Rembrandt reports six active CUs in SE0/SA0 and an empty SA1. Mesa's generic GFX10.3 pixel-shader heuristic interpreted that topology as asymmetric and returned a two-CU mask, restricting pixel shaders to one of three WGPs. The patch returns the full CU mask when an SE/SA slot is empty; it preserves the original heuristic when all populated arrays are genuinely asymmetric.

Validation through the unmodified Valheim capture harness showed repeatable default-present improvement from **22.297 FPS / 7.176 W GFX** to **44.948 and 44.962 FPS / 14.599 and 15.343 W GFX**. SQTT wave-cycle attribution changed from **97.46% / 1.27% / 1.26%** across WGP0/1/2 to **33.32% / 33.34% / 33.34%**. Immediate presentation measured **50.722 FPS** by elapsed time. These are sustained main-menu results, not a claim of identical playable-world Windows parity or a raw harness GREEN verdict.

The correction changes no firmware, ACPI, SMU, kernel, clock-gating, or power-limit state. Only RADV is replaced, using an atomic in-place install with a verified stock backup for rollback.

### Native OSD

The `xiaomi-power-osd@mhe10` extension exports `org.tm2119.PowerProfile.ShowProfile` on the GNOME Shell session bus. It uses `osdWindowManager.showOne()` on newer Shell releases and `osdWindowManager.show()` on GNOME 45–48.

## License

GPL-3.0-or-later. The bundled `acpi_call` source retains its original copyright and license; see `acpi-call/acpi_call.c` and `LICENSE`.
