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
KERNEL="$(uname -r)"
STATE_DIR=/var/lib/tm2119-power
POLICY_DIR=/etc/tm2119-power
POLICY_CONFIG="$POLICY_DIR/policy.conf"
AUTO_POWER_EXT_DIR="$USER_HOME/.local/share/gnome-shell/extensions/auto-power-profile@dmy3k.github.io"

echo "Installing TM2119 Power Control for $DESKTOP_USER ($MANAGER)"
install_runtime_dependencies "$MANAGER"
"$ROOT/scripts/build-install-power-profiles-daemon.sh" --install-deps

# Rembrandt reports two shader arrays per SE with all six CUs in SA0.  Stock
# RADV then limits pixel shaders to 2 of 6 CUs, roughly halving game frame
# rates.  Provision sandbox-verified upstream-fixed distribution RADV drivers
# for every installed driver path instead of building Mesa from source.
"$ROOT/scripts/provision-fixed-radv.sh"

# Compile the SSDT into .build/ (gitignored) so installing never modifies
# tracked files in the repo tree; acpi/tm2119-runtime.dsl is the source.
install -d "$ROOT/.build"
iasl -ve -p "$ROOT/.build/tm2119-runtime" "$ROOT/acpi/tm2119-runtime.dsl" >/dev/null

install -d /usr/local/lib/tm2119-power /usr/local/share/tm2119 \
    /usr/local/libexec /usr/local/bin \
    /etc/systemd/system/power-profiles-daemon.service.d "$STATE_DIR" \
    "$POLICY_DIR" /run/tm2119-power \
    /etc/dbus-1/system.d /usr/share/polkit-1/actions /etc/polkit-1/rules.d
rm -rf /usr/local/lib/tm2119-power/tm2119_power
install -d /usr/local/lib/tm2119-power/tm2119_power
install -m 0644 "$ROOT"/power/tm2119_power/*.py /usr/local/lib/tm2119-power/tm2119_power/
install -m 0644 "$ROOT/.build/tm2119-runtime.aml" /usr/local/share/tm2119/tm2119-runtime.aml
install -m 0755 "$ROOT/scripts/tm2119-power-profile" /usr/local/bin/tm2119-power-profile
install -m 0755 "$ROOT/scripts/tm2119-cu-fix.sh" /usr/local/bin/tm2119-cu-fix
# Provisioning verified every installed RADV driver path as upstream-fixed;
# retire legacy custom payloads, pre-fix backups, manifests, and overrides.
unset VK_ICD_FILENAMES VK_DRIVER_FILES
/usr/local/bin/tm2119-cu-fix fix
install -m 0644 "$ROOT/modules-load/tm2119-power.conf" /etc/modules-load.d/tm2119-power.conf
install -m 0644 "$ROOT/systemd/tm2119-power-profile.service" /etc/systemd/system/tm2119-power-profile.service
install -m 0644 "$ROOT/systemd/power-profiles-daemon.tm2119.conf" \
    /etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf

# System D-Bus policy, polkit action, and desktop-user-scoped polkit rule.
install -m 0644 "$ROOT/systemd/org.tm2119.PowerPolicy.conf" \
    /etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf
install -m 0644 "$ROOT/systemd/org.tm2119.power-policy.policy" \
    /usr/share/polkit-1/actions/org.tm2119.power-policy.policy
sed "s|@DESKTOP_USER@|$DESKTOP_USER|g" \
    "$ROOT/systemd/50-tm2119-power-policy.rules.in" \
    > /etc/polkit-1/rules.d/50-tm2119-power-policy.rules
chmod 0644 /etc/polkit-1/rules.d/50-tm2119-power-policy.rules
printf '%s\n' "$DESKTOP_USER" > "$POLICY_DIR/desktop-user"
chmod 0644 "$POLICY_DIR/desktop-user"

FALLBACK_ACPI_KO=/usr/local/lib/tm2119-power/acpi_call.ko
ACPI_MODULE_INFO="$(modinfo -n acpi_call 2>/dev/null || true)"
if ! modprobe acpi_call >/dev/null 2>&1; then
    [ -d "/lib/modules/$KERNEL/build" ] || fail "Kernel build directory is missing: /lib/modules/$KERNEL/build"
    ACPI_BUILD="$ROOT/.build/acpi-call"
    rm -rf "$ACPI_BUILD"
    install -d "$ACPI_BUILD"
    cp "$ROOT/acpi-call/acpi_call.c" "$ROOT/acpi-call/Makefile" "$ACPI_BUILD/"
    make -C "$ACPI_BUILD" KVER="$KERNEL"
    install -d "/lib/modules/$KERNEL/extra"
    install -m 0644 "$ACPI_BUILD/acpi_call.ko" "/lib/modules/$KERNEL/extra/acpi_call.ko"
    install -m 0644 "$ACPI_BUILD/acpi_call.ko" "$FALLBACK_ACPI_KO"
    record_acpi_module "$STATE_DIR" "/lib/modules/$KERNEL/extra/acpi_call.ko"
    depmod -a "$KERNEL"
    modprobe acpi_call
else
    # Reinstalling on a kernel where the custom module already loads must keep
    # or recreate the fallback module used by ensure_acpi().
    CUSTOM_MODULE=
    case "$ACPI_MODULE_INFO" in
        /lib/modules/*/extra/acpi_call.ko)
            if [ -f "$ACPI_MODULE_INFO" ]; then
                CUSTOM_MODULE="$ACPI_MODULE_INFO"
            fi
            ;;
    esac
    if [ -z "$CUSTOM_MODULE" ] && [ -f "/lib/modules/$KERNEL/extra/acpi_call.ko" ]; then
        CUSTOM_MODULE="/lib/modules/$KERNEL/extra/acpi_call.ko"
    fi
    if [ -n "$CUSTOM_MODULE" ]; then
        record_acpi_module "$STATE_DIR" "$CUSTOM_MODULE"
        if [ ! -f "$FALLBACK_ACPI_KO" ]; then
            install -m 0644 "$CUSTOM_MODULE" "$FALLBACK_ACPI_KO"
        fi
    fi
fi
modprobe acpi_configfs

systemctl daemon-reload
# Ensure the patched PPD is running before recording/configuring amdgpu_dpm.
systemctl restart power-profiles-daemon.service
# Reload/restart the system bus so the new policy permits owning
# org.tm2119.PowerPolicy before the service starts (including first install).
systemctl try-reload-or-restart dbus-broker.service 2>/dev/null || \
    systemctl try-reload-or-restart dbus.service 2>/dev/null || true

# Record conflict originals once, migrate old settings without overwriting an
# existing policy config, mask falcond, disable conflicting automation, and
# configure the supported amdgpu_dpm action.
PYTHONPATH="$ROOT/power" /usr/bin/python3 -m tm2119_power.migration install \
    --desktop-user "$DESKTOP_USER" \
    --config-path "$POLICY_CONFIG" \
    --auto-power-ext-dir "$AUTO_POWER_EXT_DIR"

# Install/update the OSD extension (including prefs.js and ShowWarning),
# keeping xiaomi-power-osd@mhe10 enabled.
runuser -u "$DESKTOP_USER" -- env HOME="$USER_HOME" \
    XDG_RUNTIME_DIR="/run/user/$USER_UID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$USER_UID/bus" \
    "$ROOT/scripts/install-power-osd.sh"

systemctl reenable tm2119-power-profile.service
systemctl restart tm2119-power-profile.service
for _ in 1 2 3 4 5 6; do
    if busctl --system status org.tm2119.PowerPolicy >/dev/null 2>&1; then
        break
    fi
    sleep 0.5
done

systemctl --no-pager --full is-active tm2119-power-profile.service power-profiles-daemon.service
if busctl --system status org.tm2119.PowerPolicy >/dev/null 2>&1; then
    echo "Policy API: org.tm2119.PowerPolicy active"
else
    echo "Warning: tm2119-power-profile has not acquired org.tm2119.PowerPolicy" >&2
fi
echo "Installed. Current profile: $(powerprofilesctl get)"
echo "CLI: tm2119-power-profile status"
