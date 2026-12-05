#!/usr/bin/env bash
set -euo pipefail

if [ "$(id -u)" != 0 ]; then
    exec sudo "$0" "$@"
fi

# Do not write CPU boost. The custom TuneD profiles deliberately leave it
# unmanaged because enabling it causes heat and battery-boot problems.
[ "$(< /sys/devices/system/cpu/cpufreq/boost)" = 0 ] || {
    echo 'Error: CPU boost must remain disabled.' >&2
    exit 1
}

systemctl disable --now tm2119-hotkeyd.service tuned-ppd.service tuned.service 2>/dev/null || true
systemctl disable --now tm2119-power-profile.service tm2119-native-profile.service 2>/dev/null || true
rm -f /etc/systemd/system/tm2119-hotkeyd.service \
    /usr/local/libexec/tm2119-hotkeyd \
    /etc/systemd/system/tm2119-power-profile.service \
    /etc/systemd/system/tm2119-native-profile.service \
    /etc/systemd/system/power-profiles-daemon.service.d/50-tm2119-native-platform.conf \
    /etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf \
    /etc/modules-load.d/tm2119-power.conf \
    /usr/local/bin/tm2119-power-profile \
    /usr/local/libexec/power-profiles-daemon-tm2119
systemctl daemon-reload

[ "$(< /sys/devices/system/cpu/cpufreq/boost)" = 0 ] || {
    echo 'Error: CPU boost changed unexpectedly.' >&2
    exit 1
}

# Keep the boost-neutral TuneD configuration and every backup in place. This
# makes re-enabling safe and avoids restoring a stock profile that manages
# boost. Distribution packages are not removed or replaced.
echo 'Disabled TM2119 power management. Boost-neutral configuration and backups were retained.'
echo 'Re-enable with: sudo systemctl enable --now tuned.service tuned-ppd.service tm2119-hotkeyd.service'
