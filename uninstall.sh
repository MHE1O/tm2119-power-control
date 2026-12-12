#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
if [ "$(id -u)" != 0 ]; then
    exec sudo "$0" "$@"
fi

# shellcheck source=scripts/common.sh
source "$ROOT/scripts/common.sh"
UUID=xiaomi-power-osd@mhe10
STATE_DIR=/var/lib/tm2119-power

# Restore the stock RADV driver before removing the patched payload and helper.
if [ -x /usr/local/bin/tm2119-cu-fix ]; then
    /usr/local/bin/tm2119-cu-fix restore || \
        echo "Warning: could not restore the stock RADV driver automatically" >&2
fi
systemctl disable --now tm2119-power-profile.service 2>/dev/null || true
rm -f /etc/systemd/system/tm2119-power-profile.service
rm -f /etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf
rm -f /usr/local/libexec/power-profiles-daemon-tm2119
rm -f /usr/local/bin/tm2119-power-profile /usr/local/bin/tm2119-cu-fix
rm -f /etc/modules-load.d/tm2119-power.conf
rm -f /etc/environment.d/90-tm2119-radv.conf /etc/profile.d/tm2119-radv.sh
rm -f /usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json
rm -rf /usr/local/lib/tm2119-power/mesa
rm -rf /usr/local/lib/tm2119-power /usr/local/share/tm2119

if [ -f "$STATE_DIR/acpi-call-module" ]; then
    MODULE="$(< "$STATE_DIR/acpi-call-module")"
    case "$MODULE" in
        /lib/modules/*/extra/acpi_call.ko)
            rm -f "$MODULE"
            KERNEL="$(basename "$(dirname "$(dirname "$MODULE")")")"
            depmod -a "$KERNEL"
            ;;
    esac
fi
rm -rf "$STATE_DIR"

if [ -d /sys/kernel/config/acpi/table/tm2119 ]; then
    rmdir /sys/kernel/config/acpi/table/tm2119 || true
fi

if DESKTOP_USER="$(desktop_user)"; then
    USER_HOME="$(getent passwd "$DESKTOP_USER" | cut -d: -f6)"
    USER_UID="$(id -u "$DESKTOP_USER")"
    runuser -u "$DESKTOP_USER" -- env HOME="$USER_HOME" \
        XDG_RUNTIME_DIR="/run/user/$USER_UID" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$USER_UID/bus" \
        gnome-extensions disable "$UUID" 2>/dev/null || true
    rm -rf "$USER_HOME/.local/share/gnome-shell/extensions/$UUID"
fi

systemctl daemon-reload
systemctl restart power-profiles-daemon.service
systemctl --no-pager --full is-active power-profiles-daemon.service
echo "Removed TM2119 Power Control and restored the distribution power-profiles-daemon."
