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
    /usr/local/libexec /usr/local/bin /usr/src \
    /etc/systemd/system/power-profiles-daemon.service.d "$STATE_DIR" \
    "$POLICY_DIR" /run/tm2119-power \
    /etc/dbus-1/system.d /usr/share/polkit-1/actions /etc/polkit-1/rules.d
rm -rf /usr/local/lib/tm2119-power/tm2119_power
install -d /usr/local/lib/tm2119-power/tm2119_power
install -m 0644 "$ROOT"/power/tm2119_power/*.py /usr/local/lib/tm2119-power/tm2119_power/
install -m 0644 "$ROOT/power/optimizulina.py" /usr/local/lib/tm2119-power/optimizulina.py
install -m 0644 "$ROOT/.build/tm2119-runtime.aml" /usr/local/share/tm2119/tm2119-runtime.aml
install -m 0755 "$ROOT/scripts/tm2119-power-profile" /usr/local/bin/tm2119-power-profile
install -m 0755 "$ROOT/scripts/tm2119-acpi-provision.sh" /usr/local/bin/tm2119-acpi-provision
install -m 0644 "$ROOT/scripts/common.sh" /usr/local/lib/tm2119-power/common.sh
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

ACPI_DKMS_NAME=tm2119_acpi_call
ACPI_DKMS_VERSION=1.2.2
ACPI_SOURCE_DIR="/usr/src/${ACPI_DKMS_NAME}-${ACPI_DKMS_VERSION}"
FALLBACK_ACPI_KO=/usr/local/lib/tm2119-power/acpi_call.ko
MOK_PUB=/var/lib/dkms/mok.pub

# Install the bundled source even when reusing another managed provider so the
# service-start helper always has a direct-compile recovery path.
rm -rf "$ACPI_SOURCE_DIR"
install -d "$ACPI_SOURCE_DIR"
install -m 0644 "$ROOT/acpi-call/acpi_call.c" "$ROOT/acpi-call/Makefile" \
    "$ROOT/acpi-call/dkms.conf" "$ACPI_SOURCE_DIR/"

PROVIDER="$(acpi_managed_provider || true)"
PROVIDER_MODULE=
if [ -n "$PROVIDER" ]; then
    PROVIDER_MODULE="$(acpi_provider_module_path || true)"
    echo "Reusing existing managed acpi_call provider: $PROVIDER${PROVIDER_MODULE:+ ($PROVIDER_MODULE)}"
fi

# Remove legacy manually copied modules before DKMS installation so a legacy
# /extra/acpi_call.ko cannot be mistaken for (or collide with) the DKMS output.
while IFS= read -r MODULE; do
    case "$MODULE" in
        /lib/modules/*/extra/acpi_call.ko) ;;
        *) continue ;;
    esac
    if [ -n "$PROVIDER" ] && \
        acpi_module_is_provider_owned "$MODULE" "$PROVIDER" "$PROVIDER_MODULE"; then
        continue
    fi
    MODULE_KERNEL="${MODULE#/lib/modules/}"
    MODULE_KERNEL="${MODULE_KERNEL%%/*}"
    if dkms_installed_for_kernel "$ACPI_DKMS_NAME" "$ACPI_DKMS_VERSION" "$MODULE_KERNEL"; then
        continue
    fi
    record_acpi_module "$STATE_DIR" "$MODULE"
    if [ -e "$MODULE" ]; then
        rm -f "$MODULE"
        if [ -e "$MODULE" ]; then
            fail "Could not remove legacy acpi_call module: $MODULE"
        fi
        depmod -a "$MODULE_KERNEL" 2>/dev/null || true
    fi
done < <(
    read_acpi_modules "$STATE_DIR"
    for CANDIDATE in /lib/modules/*/extra/acpi_call.ko; do
        [ -e "$CANDIDATE" ] && printf '%s\n' "$CANDIDATE"
    done
)

if [ -z "$PROVIDER" ]; then
    if ! dkms_registration_exists "$ACPI_DKMS_NAME" "$ACPI_DKMS_VERSION"; then
        dkms add -m "$ACPI_DKMS_NAME" -v "$ACPI_DKMS_VERSION" || \
            fail "Failed to register $ACPI_DKMS_NAME/$ACPI_DKMS_VERSION with DKMS"
    fi
    if ! dkms_installed_for_kernel "$ACPI_DKMS_NAME" "$ACPI_DKMS_VERSION" "$KERNEL"; then
        dkms build -m "$ACPI_DKMS_NAME" -v "$ACPI_DKMS_VERSION" -k "$KERNEL" || \
            fail "Failed to build $ACPI_DKMS_NAME/$ACPI_DKMS_VERSION for $KERNEL"
        dkms install -m "$ACPI_DKMS_NAME" -v "$ACPI_DKMS_VERSION" -k "$KERNEL" || \
            fail "Failed to install $ACPI_DKMS_NAME/$ACPI_DKMS_VERSION for $KERNEL"
    fi
fi

# The old fallback copy is removed only after automatic provisioning succeeds.
if [ -e "$FALLBACK_ACPI_KO" ]; then
    rm -f "$FALLBACK_ACPI_KO"
fi

if ! modprobe acpi_call >/dev/null 2>&1; then
    if secure_boot_enabled && ! mok_key_enrolled "$MOK_PUB"; then
        echo "Warning: Secure Boot is enabled and the acpi_call module signing key is not enrolled." >&2
        echo "Enroll the generated key and reboot before automatic profiles can use ACPI:" >&2
        echo "  sudo mokutil --import $MOK_PUB" >&2
        echo "After the reboot, tm2119-power-profile.service will retry loading acpi_call automatically." >&2
    else
        fail "acpi_call module is not available for $KERNEL after DKMS provisioning"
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

# Install/update the top-bar UI/OSD extension (including its compiled schema),
# keeping xiaomi-power-osd@mhe10 enabled. A UI failure must not block the policy
# service restart below.
OSD_RC=0
runuser -u "$DESKTOP_USER" -- env HOME="$USER_HOME" \
    XDG_RUNTIME_DIR="/run/user/$USER_UID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$USER_UID/bus" \
    "$ROOT/scripts/install-power-osd.sh" || OSD_RC=$?
if [ "$OSD_RC" -ne 0 ]; then
    echo "Warning: top-bar UI/OSD extension installation failed (exit $OSD_RC); continuing with policy service restart" >&2
fi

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
