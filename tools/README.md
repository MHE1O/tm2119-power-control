# Developer power-measurement tool

`tools/measure-power.sh` is **developer-only** and is not installed by
`install.sh` (the root installers never copy or reference `tools/`). It provides a
repeatable idle power measurement for the TM2119 so policy and side-effect changes
can be compared under controlled conditions. See the
[repository map](../docs/maintenance/repo-map.md) and
[architecture overview](../docs/architecture/overview.md).

## Usage

```sh
tools/measure-power.sh [duration_seconds] [sample_interval_seconds]
```

Defaults are a 30 s window with 1 s sampling. For example:

```sh
tools/measure-power.sh 30 1
```

The script only reads sysfs/debugfs-style power and GPU telemetry, `gdctl show`,
`systemctl show`, and `/proc`; it does not change power profiles or system settings.
Run it as the desktop user on battery with the same display brightness, refresh
mode, and background workload for each comparison.

## Methodology

Use the tool before/after enabling policy features and under controlled toggles to
prove the achievable idle floor without fabricating savings. Keep the power source
(battery), display state, and running applications constant across runs, and compare
windows of equal length. The historical measurements in the repository used a
repeatable 30 s window, sampling:

- idle battery `power_now` (`/sys/class/power_supply/BAT0/power_now`),
- GPU hwmon PPT (`power1_input` or `power1_average` from the amdgpu hwmon node),
- `pp_dpm_sclk` before/after and the `power_dpm_force_performance_level` DPM level,
- display refresh before/after via `gdctl show`,
- brightness (`brightness/max_brightness`),
- the daemon's CPU percentage from `/proc/<MainPID>/stat` over the window, and
- `gdbus` process count samples.

## Output fields

The script prints `key=value` lines: `window_seconds`, `samples`, `power_source`,
`battery_capacity_percent`, `battery_status`, `battery_power_now_avg_w`,
`gpu_ppt_avg_w`, `gpu_ppt_max_w`, `gpu_dpm_level`, `gpu_sclk_before`,
`gpu_sclk_after`, `refresh_before`, `refresh_after`, `brightness`,
`daemon_main_pid`, `daemon_cpu_percent`, and `gdbus_process_samples_avg`.

Fields whose source is unavailable print `unknown`/`unavailable` or `0` rather than
failing the run (for example on a machine without `gdctl` or the amdgpu hwmon node).

## Requirements

- Bash, `awk`, `date`, `sleep`, `pgrep`, and `systemctl` (standard on the target
  laptop).
- `/sys/class/power_supply/BAT0` (or `/sys/class/power_supply/ACAD/online` for AC
  state) and the amdgpu hwmon node for GPU power.
- `gdctl` for refresh-mode reporting (optional; reports unavailable without it).
