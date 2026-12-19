#!/usr/bin/env bash
# Optional, separate installer for the in-repo dmem-priority component.
# Manages ONLY /usr/local/sbin/dmem-priority,
# /usr/local/lib/dmem-priority/optimizulina.py (the self-contained shared
# Optimizulina detector copy), /etc/systemd/system/dmem-priority.service, and
# (if absent) /etc/dmem-priority.conf. It never touches TM2119 power-control
# runtime files, root install.sh/uninstall.sh, or the out-of-repo archive.
#
# Running this script changes live system state; do so only with explicit user
# consent. Full dmem accounting reset needs a reboot.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
ROOT_PREFIX="${DMEM_PRIORITY_ROOT:-}"
SYSTEMCTL="${DMEM_PRIORITY_SYSTEMCTL:-systemctl}"
if [ -z "$ROOT_PREFIX" ] && [ "$(id -u)" != 0 ]; then
    exec sudo "$0" "$@"
fi

DAEMON="$ROOT_PREFIX/usr/local/sbin/dmem-priority"
LIB_DIR="$ROOT_PREFIX/usr/local/lib/dmem-priority"
OPTIMIZULINA="$LIB_DIR/optimizulina.py"
OPTIMIZULINA_SRC="$ROOT/../power/optimizulina.py"
UNIT="$ROOT_PREFIX/etc/systemd/system/dmem-priority.service"
CONF="$ROOT_PREFIX/etc/dmem-priority.conf"

if [ ! -f "$OPTIMIZULINA_SRC" ]; then
    echo "Error: shared detector source not found: $OPTIMIZULINA_SRC" >&2
    echo "Run this installer from a complete repository checkout (dmem-priority/ next to power/)." >&2
    exit 1
fi

echo "Installing dmem-priority component artifacts only:"
echo "  $DAEMON"
echo "  $OPTIMIZULINA (shared Optimizulina detector)"
echo "  $UNIT"
echo "  $CONF (installed only if absent)"

install -d "$(dirname "$DAEMON")" "$LIB_DIR" "$(dirname "$UNIT")" "$(dirname "$CONF")"
install -m 0755 "$ROOT/dmem-priority" "$DAEMON"
install -m 0644 "$OPTIMIZULINA_SRC" "$OPTIMIZULINA"
install -m 0644 "$ROOT/dmem-priority.service" "$UNIT"
if [ -e "$CONF" ]; then
    echo "Preserving existing config: $CONF"
else
    install -m 0644 "$ROOT/dmem-priority.conf" "$CONF"
    echo "Installed default config: $CONF"
fi

"$SYSTEMCTL" daemon-reload
"$SYSTEMCTL" enable dmem-priority.service
"$SYSTEMCTL" restart dmem-priority.service
echo "dmem-priority.service enabled and started."
echo "Reboot caveat: the dmem controller chain and VRAM charged before dmem was"
echo "enabled are only fully reset by a reboot; the service re-enables the chain at boot."
echo "Do not reboot or restart/disable the service without user consent."
