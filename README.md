# TM2119 Power Control

Update-resistant CPU power profiles and Fn+K monitoring for the **Xiaomi Book Pro 14 2022 (TM2119 / XMCC2119)** with a Ryzen 6000 Rembrandt APU. The current implementation uses distribution **TuneD + tuned-ppd** packages, four small profile files, and a read-only firmware-state monitor.

> ## NEVER enable CPU boost
>
> **Do not write `1` to any `cpufreq/boost` file. Do not add `boost=1` or `no_turbo=0` to a TuneD profile. Do not select or inherit stock TuneD profiles that manage boost.**
>
> Boost is intentionally disabled by the laptop owner to reduce everyday heat. Enabling it can also make this laptop fail to boot on battery. The custom profiles therefore leave boost completely unmanaged; they only set the CPU governor and energy-performance preference (EPP). The installer refuses to run if boost is enabled and checks that it remains `0`.

## What this now does

- **Power Saver:** `powersave` governor, `power` EPP.
- **Balanced on AC:** `powersave` governor, `balance_performance` EPP.
- **Balanced on battery:** `powersave` governor, `balance_power` EPP.
- **Performance:** `powersave` governor, `performance` EPP, **without CPU boost**.
- Integrates with GNOME through the standard power-profiles D-Bus API provided by `tuned-ppd`.
- Includes a native GNOME Shell OSD for Fn+K profile changes.
- Uses stock kernel interfaces and distribution packages; no kernel module, compiled ACPI table, patched daemon, or graphics-driver replacement is required.

The daemon writes CPU policy only; it never writes Xiaomi EC/SMU power limits. Physical Fn+K is different: the laptop firmware handles that key itself and applies its own profile-specific power table, as documented below. Windows-equivalent peak performance is not claimed because CPU boost is deliberately off.

## Why this survives updates

The active configuration has no inheritance from stock TuneD profiles. In particular, the stock `balanced` and `powersave` profiles are not used because they contain boost directives and may also manage ACPI platform profiles. Kernel updates require no module rebuild, Mesa updates require no driver repair, and TuneD package updates do not require adapting a patched executable.

Do not add another power manager such as PPD, TLP, auto-cpufreq, or system76-power alongside this setup. `power-profiles-daemon` conflicts with `tuned-ppd`; the Fedora/Nobara installer allows the package manager to remove PPD.

## Installation

**Supported by this installer:** Fedora/Nobara (`dnf`), Arch (`pacman`), and Ubuntu/Debian (`apt`). The current configuration has been tested on Nobara with TuneD 2.28.0; other distributions must provide both `tuned` and `tuned-ppd`.

CPU boost must already be disabled. The installer never disables or enables it for you.

Run from a logged-in GNOME session:

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git
cd tm2119-power-control
./install.sh
```

The installer:

1. Verifies the TM2119/XMCC2119 board and requires global and per-policy boost to read `0`.
2. Masks TuneD services before package installation so a distribution cannot auto-start a stock boost-managing profile.
3. Installs `tuned` and `tuned-ppd`, then installs only the four custom profiles and their PPD mappings.
4. Preserves the current desktop power profile when available, defaulting to `tm2119-balanced` on a fresh installation.
5. Disables the old TM2119 synchronization services and removes their boot-time `acpi_call` configuration and PPD overrides.
6. Verifies read-only firmware access, enables TuneD, tuned-ppd, and the Fn+K monitor, then checks boost again.
7. Installs and enables the native GNOME Shell OSD extension for the logged-in desktop user and compares its loaded version with the installed version.

GNOME 50 can keep an older extension cached for the entire login session. If the installer reports a cached version, **log out and back in once**; disabling and re-enabling the extension does not replace that cached code. The corrected OSD uses `osdWindowManager.showAll()` on current GNOME versions and the older `show()` API where required.

Configuration backups are written to `/var/lib/tm2119-power/tuned-migration-<timestamp>`. Existing RADV backups and other migration backups are preserved.

## Usage

Use GNOME Quick Settings, or select a TuneD profile directly:

```sh
sudo tuned-adm profile tm2119-eco
sudo tuned-adm profile tm2119-balanced
sudo tuned-adm profile tm2119-balanced-battery
sudo tuned-adm profile tm2119-performance
```

For normal desktop use, GNOME Quick Settings is preferred because tuned-ppd also handles the battery-aware Balanced mapping. Check the result with:

```sh
tuned-adm active
tuned-adm verify
busctl get-property net.hadess.PowerProfiles \
    /net/hadess/PowerProfiles net.hadess.PowerProfiles ActiveProfile
cat /sys/devices/system/cpu/cpufreq/boost
```

The last command must print `0`. Service health:

```sh
systemctl status tuned.service tuned-ppd.service tm2119-hotkeyd.service
journalctl -u tuned.service -u tuned-ppd.service -u tm2119-hotkeyd.service
```

## Fn+K native monitor

The TM2119 firmware changes its **STNM** mode byte on Fn+K, although the tested WMI input path did not emit a usable key event. `tm2119-hotkeyd` reads that existing firmware byte directly and maps it to GNOME:

- `0x01` → Balanced
- `0x02` → Power Saver
- `0x03` → Performance

The monitor opens `/dev/mem` with `O_RDONLY` and reads only the model-specific STNM address. It never writes physical memory, firmware, ACPI platform profiles, or CPU boost. The installer verifies that this read-only access works before enabling the service; kernels that block it are rejected rather than falling back to `acpi_call` or a custom driver.

This is one-way **Fn+K → GNOME** synchronization. Selecting a profile in GNOME changes CPU policy but does not write the Xiaomi EC power table. The incompatible generic ACPI `platform_profile` mapping remains disabled.

### Firmware TDP behavior

The DSDT's physical Fn+K handler (`_Q24`) calls `HPTC(STNM)` after the firmware key event. `HPTC` selects a power table from the adapter, battery, and platform state and submits its STAPM, slow PPT, fast PPT, temperature, and current limits through the firmware's existing `ALIB` interface. Thus **Fn+K changes firmware power limits independently of the Linux monitor**; the monitor neither performs nor blocks that firmware operation.

On the test laptop, the read-only EC selectors were `PTID=0`, `SSAC=3`, `SSDC=3`, with a 65 W adapter and a full battery. That selects the `HDC3` branch, whose encoded power requests are:

| Fn+K mode | STAPM / sustained | Slow PPT | Fast PPT |
| --- | ---: | ---: | ---: |
| Power Saver / Eco | 10 W | 10 W | 30 W |
| Balanced | 28 W | 28 W | 45 W |
| Performance / Turbo | 30 W | 30 W | 50 W |

These are the firmware's encoded requests for that specific branch, not universal values for every adapter or battery state. Other DSDT branches contain different limits. They also do not re-enable CPU boost: the owner's boost-off setting still caps peak CPU behavior.

The table selection and values were verified from the live EC selectors and decompiled firmware. Independent SMU PM-table readback was unavailable because the stock kernel's strict `/dev/mem` policy blocked RyzenAdj. This project does not weaken that policy with `iomem=relaxed` or install a custom kernel driver merely to obtain telemetry.

## Graphics driver

The distribution RADV driver is used unchanged. This installer does not download, patch, replace, or repair Mesa. The legacy ACPI, PPD, WMI, and Mesa sources remaining in the repository are historical and are not used by `install.sh`.

## Disabling / uninstallation

```sh
./uninstall.sh
```

This disables TuneD and tuned-ppd and removes legacy TM2119 service hooks. It deliberately **retains the boost-neutral TuneD configuration and all backups**, so re-enabling the services cannot select a stock boost-managing profile. It does not reinstall PPD, because the tested PPD path attempted unsupported boost writes on this model.

Re-enable the native setup with:

```sh
sudo systemctl enable --now tuned.service tuned-ppd.service tm2119-hotkeyd.service
```

## Verified behavior on the test laptop

All four TuneD profiles were applied individually. Each selected the expected governor and EPP on every CPU policy, while global and per-policy boost remained `0`. Power Saver, Balanced, and Performance were also switched through the power-profiles D-Bus API and reported the correct active profile. Physical Fn+K transitions were recorded in the monitor journal, and direct root-to-session OSD D-Bus calls completed successfully. `tuned-adm verify` passed for the final Balanced configuration.

Visible OSD verification requires the corrected extension version to be loaded as described above; a successful D-Bus call alone is not treated as proof that GNOME displayed it. These checks also do not establish independent SMU power-limit readback, battery runtime, or a specific temperature under every workload.

## License

GPL-3.0-or-later. Legacy bundled sources retain their original copyright and license notices.
