#!/usr/bin/env bash
# Repeatable idle power measurement for the TM2119.
# Usage: scripts/measure-power.sh [duration_seconds] [sample_interval_seconds]
set -euo pipefail

DURATION="${1:-30}"
INTERVAL="${2:-1}"
BAT=/sys/class/power_supply/BAT0

gpu_hwmon=
for hwmon in /sys/class/hwmon/hwmon*; do
    if [ -f "$hwmon/name" ] && [ "$(cat "$hwmon/name" 2>/dev/null)" = "amdgpu" ]; then
        gpu_hwmon="$hwmon"
        break
    fi
done
GPU_POWER=""
if [ -n "$gpu_hwmon" ]; then
    if [ -f "$gpu_hwmon/power1_input" ]; then
        GPU_POWER="$gpu_hwmon/power1_input"
    elif [ -f "$gpu_hwmon/power1_average" ]; then
        GPU_POWER="$gpu_hwmon/power1_average"
    fi
fi

read_ints() {
    if [ -r "$1" ]; then
        tr -s '[:space:]\n' ' ' < "$1" | sed 's/^ //;s/ $//'
    else
        echo unavailable
    fi
}

dpm_level=$(read_ints /sys/class/drm/card1/device/power_dpm_force_performance_level 2>/dev/null || true)
sclk_before=$(grep '\*' /sys/class/drm/card1/device/pp_dpm_sclk 2>/dev/null | tr -d '\n' || true)
refresh_before=$(gdctl show 2>/dev/null | awk '/Current mode/{getline; print; exit}' | tr -d ' │├└─' || true)
brightness_now=$(cat /sys/class/backlight/amdgpu_bl1/brightness 2>/dev/null || echo unavailable)
brightness_max=$(cat /sys/class/backlight/amdgpu_bl1/max_brightness 2>/dev/null || echo unavailable)
online_now=$(cat "$BAT/online" 2>/dev/null || true)
if [ -r /sys/class/power_supply/ACAD/online ]; then
    online_now=$(cat /sys/class/power_supply/ACAD/online)
fi
capacity_now=$(cat "$BAT/capacity" 2>/dev/null || echo unavailable)
status_now=$(cat "$BAT/status" 2>/dev/null || echo unavailable)

service_pid=$(systemctl show -p MainPID --value tm2119-power-profile.service 2>/dev/null || echo 0)
cpu_ticks_before=0
if [ "${service_pid:-0}" -gt 0 ] && [ -r "/proc/$service_pid/stat" ]; then
    cpu_ticks_before=$(awk '{print $14 + $15}' "/proc/$service_pid/stat")
fi
clk_tck=$(getconf CLK_TCK 2>/dev/null || echo 100)

sum_bat=0
sum_gpu=0
sum_gpu_w=0
count=0
gpu_max=0
gdbus_seen=0
start=$(date +%s)
while :; do
    now=$(date +%s)
    elapsed=$((now - start))
    if [ "$elapsed" -ge "$DURATION" ]; then
        break
    fi
    bat=$(cat "$BAT/power_now" 2>/dev/null || echo 0)
    gpu=0
    if [ -n "$GPU_POWER" ] && [ -r "$GPU_POWER" ]; then
        gpu=$(cat "$GPU_POWER" 2>/dev/null || echo 0)
    fi
    sum_bat=$((sum_bat + bat))
    sum_gpu=$((sum_gpu + gpu))
    if [ "$gpu" -gt "$gpu_max" ]; then
        gpu_max=$gpu
    fi
    count=$((count + 1))
    gdbus_count=$(pgrep -fc gdbus 2>/dev/null || true)
    gdbus_seen=$((gdbus_seen + ${gdbus_count:-0}))
    sleep "$INTERVAL"
done

cpu_ticks_after=$cpu_ticks_before
if [ "${service_pid:-0}" -gt 0 ] && [ -r "/proc/$service_pid/stat" ]; then
    cpu_ticks_after=$(awk '{print $14 + $15}' "/proc/$service_pid/stat")
fi
cpu_delta=$((cpu_ticks_after - cpu_ticks_before))
cpu_percent=$(awk -v d="$cpu_delta" -v h="$clk_tck" -v secs="$DURATION" 'BEGIN { if (secs > 0) printf "%.2f", d / h / secs * 100; else print "0.00" }')
avg_bat=$(awk -v s="$sum_bat" -v n="$count" 'BEGIN { if (n > 0) printf "%.2f", s / n / 1000000; else print "0.00" }')
avg_gpu=$(awk -v s="$sum_gpu" -v n="$count" 'BEGIN { if (n > 0) printf "%.2f", s / n / 1000000; else print "0.00" }')
max_gpu=$(awk -v s="$gpu_max" 'BEGIN { printf "%.2f", s / 1000000 }')
refresh_after=$(gdctl show 2>/dev/null | awk '/Current mode/{getline; print; exit}' | tr -d ' │├└─' || true)
sclk_after=$(grep '\*' /sys/class/drm/card1/device/pp_dpm_sclk 2>/dev/null | tr -d '\n' || true)

cat <<EOF
window_seconds=$DURATION
samples=$count
power_source=$( [ "${online_now:-0}" = "1" ] && echo ac || echo battery )
battery_capacity_percent=$capacity_now
battery_status=$status_now
battery_power_now_avg_w=$avg_bat
gpu_ppt_avg_w=$avg_gpu
gpu_ppt_max_w=$max_gpu
gpu_dpm_level=${dpm_level:-unknown}
gpu_sclk_before=${sclk_before:-unknown}
gpu_sclk_after=${sclk_after:-unknown}
refresh_before=${refresh_before:-unknown}
refresh_after=${refresh_after:-unknown}
brightness=$brightness_now/$brightness_max
daemon_main_pid=${service_pid:-0}
daemon_cpu_percent=$cpu_percent
gdbus_process_samples_avg=$(awk -v s="$gdbus_seen" -v n="$count" 'BEGIN { if (n > 0) printf "%.2f", s / n; else print "0.00" }')
EOF
