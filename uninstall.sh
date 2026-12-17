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
POLICY_DIR=/etc/tm2119-power
DESKTOP_USER_FILE="${TM2119_DESKTOP_USER_FILE:-/etc/tm2119-power/desktop-user}"
DESKTOP_USER="$(resolve_desktop_user "$DESKTOP_USER_FILE" 2>/dev/null || true)"
USER_HOME=
USER_UID=
AUTO_POWER_EXT_DIR=
if [ -n "$DESKTOP_USER" ]; then
    PASSWD_ENTRY="$(getent passwd "$DESKTOP_USER" 2>/dev/null || true)"
    USER_HOME="$(printf '%s\n' "$PASSWD_ENTRY" | cut -d: -f6)"
    USER_UID="$(id -u "$DESKTOP_USER" 2>/dev/null || true)"
    if [ -n "$USER_HOME" ] && [ -n "$USER_UID" ]; then
        AUTO_POWER_EXT_DIR="$USER_HOME/.local/share/gnome-shell/extensions/auto-power-profile@dmy3k.github.io"
    else
        USER_HOME=
        USER_UID=
    fi
fi

RESTORE_FAILED=0
SNAPSHOT_DIR="$(mktemp -d)"
trap 'rm -rf "$SNAPSHOT_DIR"' EXIT

# Preserve the small recovery files in case migration succeeds while another
# restoration step fails and deletes them.
if [ -d "$POLICY_DIR" ]; then
    cp -a "$POLICY_DIR" "$SNAPSHOT_DIR/policy"
fi
if [ -d "$STATE_DIR" ]; then
    install -d "$SNAPSHOT_DIR/state"
    for STATE_FILE in runtime-state.json conflict-state.json; do
        if [ -f "$STATE_DIR/$STATE_FILE" ]; then
            cp -a "$STATE_DIR/$STATE_FILE" "$SNAPSHOT_DIR/state/$STATE_FILE"
        fi
    done
fi

# Restore the stock RADV driver before removing the patched payload and helper.
if [ -x /usr/local/bin/tm2119-cu-fix ]; then
    if /usr/local/bin/tm2119-cu-fix restore; then
        :
    else
        echo "Error: could not restore the stock RADV driver automatically" >&2
        RESTORE_FAILED=1
    fi
elif [ -d /usr/local/lib/tm2119-power/mesa ] || [ -d "$STATE_DIR/backup" ]; then
    echo "Error: RADV restore helper /usr/local/bin/tm2119-cu-fix is unavailable; preserving RADV backup and payload" >&2
    RESTORE_FAILED=1
fi

# Stop the service first so its SIGTERM handler releases holds/inhibitions and
# restores managed side effects (the helper below also restores saved state if
# the service was already stopped).
systemctl stop tm2119-power-profile.service 2>/dev/null || true

MIGRATION_ARGS=(uninstall --config-path "$POLICY_DIR/policy.conf")
if [ -n "$DESKTOP_USER" ]; then
    MIGRATION_ARGS+=(--desktop-user "$DESKTOP_USER")
    if [ -n "$AUTO_POWER_EXT_DIR" ]; then
        MIGRATION_ARGS+=(--auto-power-ext-dir "$AUTO_POWER_EXT_DIR")
    fi
fi
if PYTHONPATH="$ROOT/power" /usr/bin/python3 -m tm2119_power.migration "${MIGRATION_ARGS[@]}"; then
    :
else
    echo "Error: conflict/side-effect restoration failed; preserving saved state for retry" >&2
    RESTORE_FAILED=1
fi

# Remove installed system integration files. Recovery artifacts are removed
# only after all restorations have been verified.
systemctl disable tm2119-power-profile.service 2>/dev/null || true
rm -f /etc/systemd/system/tm2119-power-profile.service
rm -f /etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf
rm -f /etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf
rm -f /usr/share/polkit-1/actions/org.tm2119.power-policy.policy
rm -f /etc/polkit-1/rules.d/50-tm2119-power-policy.rules
rm -f /etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf
rmdir /etc/systemd/system/xray-failover.timer.d 2>/dev/null || true
rm -f /usr/local/libexec/power-profiles-daemon-tm2119
rm -f /usr/local/bin/tm2119-power-profile
rm -f /etc/modules-load.d/tm2119-power.conf
rm -rf /usr/local/share/tm2119

# Remove every recorded custom ACPI kernel module, including older kernels.
while IFS= read -r MODULE; do
    case "$MODULE" in
        /lib/modules/*/extra/acpi_call.ko)
            rm -f "$MODULE"
            KERNEL="$(basename "$(dirname "$(dirname "$MODULE")")")"
            depmod -a "$KERNEL" 2>/dev/null || true
            ;;
    esac
done < <(read_acpi_modules "$STATE_DIR")

if [ "$RESTORE_FAILED" -eq 0 ]; then
    rm -f /etc/environment.d/90-tm2119-radv.conf /etc/profile.d/tm2119-radv.sh
    rm -f /usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json
    rm -rf "$POLICY_DIR" /run/tm2119-power
    rm -rf /usr/local/lib/tm2119-power/mesa
    rm -rf /usr/local/lib/tm2119-power
    rm -f /usr/local/bin/tm2119-cu-fix
    rm -rf "$STATE_DIR"
else
    # Migration may have deleted its own files after a successful partial
    # uninstall; put them back so a retry retains all recovery state.
    if [ -d "$SNAPSHOT_DIR/policy" ]; then
        while IFS= read -r -d '' SNAPSHOT_FILE; do
            RELATIVE="${SNAPSHOT_FILE#"$SNAPSHOT_DIR/policy/"}"
            if [ ! -e "$POLICY_DIR/$RELATIVE" ]; then
                install -d "$(dirname "$POLICY_DIR/$RELATIVE")"
                cp -a "$SNAPSHOT_FILE" "$POLICY_DIR/$RELATIVE"
            fi
        done < <(find "$SNAPSHOT_DIR/policy" -type f -print0)
    fi
    if [ -d "$SNAPSHOT_DIR/state" ]; then
        install -d "$STATE_DIR"
        for STATE_FILE in runtime-state.json conflict-state.json; do
            if [ -f "$SNAPSHOT_DIR/state/$STATE_FILE" ] && [ ! -e "$STATE_DIR/$STATE_FILE" ]; then
                cp -a "$SNAPSHOT_DIR/state/$STATE_FILE" "$STATE_DIR/$STATE_FILE"
            fi
        done
    fi
fi

if [ -d /sys/kernel/config/acpi/table/tm2119 ]; then
    rm -f /sys/kernel/config/acpi/table/tm2119/aml || true
    rmdir /sys/kernel/config/acpi/table/tm2119 || true
fi

if [ -n "$DESKTOP_USER" ] && [ -n "$USER_HOME" ] && [ -n "$USER_UID" ]; then
    runuser -u "$DESKTOP_USER" -- env HOME="$USER_HOME" \
        XDG_RUNTIME_DIR="/run/user/$USER_UID" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$USER_UID/bus" \
        gnome-extensions disable "$UUID" 2>/dev/null || true
    rm -rf "$USER_HOME/.local/share/gnome-shell/extensions/$UUID"
fi

if [ "$RESTORE_FAILED" -ne 0 ]; then
    echo "Error: uninstall did not complete cleanly; saved recovery state was preserved for retry" >&2
    exit 1
fi

systemctl daemon-reload
systemctl restart power-profiles-daemon.service
systemctl --no-pager --full is-active power-profiles-daemon.service
echo "Removed TM2119 Power Control and restored the distribution power-profiles-daemon."
