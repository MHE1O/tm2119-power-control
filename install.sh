#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
if [ "$(id -u)" != 0 ]; then
    exec sudo "$0" "$@"
fi

# shellcheck source=scripts/common.sh
source "$ROOT/scripts/common.sh"
BOARD="$(< /sys/class/dmi/id/board_name)"
case "$BOARD" in
    TM2119|XMCC2119) ;;
    *) fail "Unsupported board '$BOARD'; this package supports only TM2119 / XMCC2119" ;;
esac

MANAGER="$(detect_package_manager)"
DESKTOP_USER="$(desktop_user)" || fail "Run from the GNOME user's session with sudo ./install.sh"
USER_HOME="$(getent passwd "$DESKTOP_USER" | cut -d: -f6)"
USER_UID="$(id -u "$DESKTOP_USER")"
STATE_DIR=/var/lib/tm2119-power
PROFILES=(tm2119-eco tm2119-balanced tm2119-balanced-battery tm2119-performance)
SELECTED_PROFILE=tm2119-balanced
CURRENT_PROFILE=
if command -v powerprofilesctl >/dev/null 2>&1; then
    CURRENT_PROFILE="$(powerprofilesctl get 2>/dev/null || true)"
elif command -v busctl >/dev/null 2>&1; then
    CURRENT_PROFILE="$(busctl get-property net.hadess.PowerProfiles \
        /net/hadess/PowerProfiles net.hadess.PowerProfiles ActiveProfile 2>/dev/null || true)"
fi
case "$CURRENT_PROFILE" in
    *power-saver*) SELECTED_PROFILE=tm2119-eco ;;
    *performance*) SELECTED_PROFILE=tm2119-performance ;;
esac

# Never write the boost sysfs files. Boost must already be disabled by the
# owner: enabling it causes excess heat and can prevent booting on battery.
check_boost() {
    local file value
    file=/sys/devices/system/cpu/cpufreq/boost
    [ -r "$file" ] || fail "Cannot read $file"
    value="$(< "$file")"
    [ "$value" = 0 ] || fail "CPU boost is enabled; disable it before installing"
    for file in /sys/devices/system/cpu/cpufreq/policy*/boost; do
        [ -e "$file" ] || continue
        value="$(< "$file")"
        [ "$value" = 0 ] || fail "CPU boost is enabled in $file; disable it before installing"
    done
}

for profile in "${PROFILES[@]}"; do
    config="$ROOT/tuned/profiles/$profile/tuned.conf"
    [ -f "$config" ] || fail "Missing profile: $config"
    if grep -Eiq '^[[:space:]]*(boost|no_turbo|platform_profile|include)[[:space:]]*=' "$config"; then
        fail "Unsafe or inherited setting in $config"
    fi
done
check_boost

# Mask before package installation: some distributions enable and start TuneD
# immediately. Its stock profiles may manage boost, so they must never start.
systemctl mask --runtime tuned.service tuned-ppd.service 2>/dev/null || true
case "$MANAGER" in
    dnf)
        dnf install -y --allowerasing --setopt=install_weak_deps=False tuned tuned-ppd
        ;;
    pacman)
        pacman -S --needed --noconfirm tuned tuned-ppd
        ;;
    apt)
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y tuned tuned-ppd
        ;;
esac
check_boost

BACKUP="$STATE_DIR/tuned-migration-$(date +%Y%m%d-%H%M%S)"
install -d "$BACKUP"
for file in active_profile profile_mode ppd.conf ppd_base_profile; do
    if [ -e "/etc/tuned/$file" ]; then
        cp -a "/etc/tuned/$file" "$BACKUP/$file"
    fi
done
printf '%s\n' "$BACKUP" > "$STATE_DIR/latest-tuned-migration"

# Retire only the old TM2119 control path. Preserve all RADV and migration
# backups, and never rebuild acpi_call, AML, PPD, or Mesa.
systemctl disable --now tm2119-power-profile.service tm2119-native-profile.service 2>/dev/null || true
rm -f /etc/systemd/system/tm2119-power-profile.service \
    /etc/systemd/system/tm2119-native-profile.service \
    /etc/systemd/system/power-profiles-daemon.service.d/50-tm2119-native-platform.conf \
    /etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf \
    /etc/modules-load.d/tm2119-power.conf \
    /usr/local/bin/tm2119-power-profile \
    /usr/local/libexec/power-profiles-daemon-tm2119

for profile in "${PROFILES[@]}"; do
    install -d "/etc/tuned/profiles/$profile"
    install -m 0644 "$ROOT/tuned/profiles/$profile/tuned.conf" \
        "/etc/tuned/profiles/$profile/tuned.conf"
done
install -m 0644 "$ROOT/tuned/ppd.conf" /etc/tuned/ppd.conf
install -m 0755 "$ROOT/power/tm2119_hotkeyd.py" /usr/local/libexec/tm2119-hotkeyd
install -m 0644 "$ROOT/systemd/tm2119-hotkeyd.service" /etc/systemd/system/tm2119-hotkeyd.service
printf '%s\n' "$SELECTED_PROFILE" > /etc/tuned/active_profile
printf 'manual\n' > /etc/tuned/profile_mode
printf 'balanced\n' > /etc/tuned/ppd_base_profile

# Fn+K support reads exactly one firmware byte. Refuse systems where the
# kernel blocks read-only /dev/mem access instead of loading a custom module.
/usr/bin/python3 -c 'import os; f = os.open("/dev/mem", os.O_RDONLY); assert len(os.pread(f, 1, 0xFE0B047E)) == 1; os.close(f)' || \
    fail "Read-only firmware profile access is unavailable on this kernel"

systemctl unmask tuned.service tuned-ppd.service
systemctl unmask --runtime tuned.service tuned-ppd.service
systemctl daemon-reload
systemctl enable tuned.service tuned-ppd.service tm2119-hotkeyd.service
systemctl restart tuned.service
tuned-adm profile "$SELECTED_PROFILE"
check_boost
systemctl restart tuned-ppd.service
systemctl restart tm2119-hotkeyd.service
check_boost

runuser -u "$DESKTOP_USER" -- env HOME="$USER_HOME" \
    XDG_RUNTIME_DIR="/run/user/$USER_UID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$USER_UID/bus" \
    "$ROOT/scripts/install-power-osd.sh"

systemctl --no-pager --full is-active tuned.service tuned-ppd.service tm2119-hotkeyd.service
tuned-adm active
printf 'GNOME profile: '
busctl get-property net.hadess.PowerProfiles /net/hadess/PowerProfiles \
    net.hadess.PowerProfiles ActiveProfile
printf 'Global CPU boost (must remain 0): '
cat /sys/devices/system/cpu/cpufreq/boost
printf 'Configuration backup: %s\n' "$BACKUP"
echo 'Installed. Use GNOME Quick Settings to change power profiles.'
