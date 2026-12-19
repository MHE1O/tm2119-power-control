#!/usr/bin/env bash
# Optional, separate uninstaller for the in-repo dmem-priority component.
# Removes ONLY /usr/local/sbin/dmem-priority,
# /usr/local/lib/dmem-priority/optimizulina.py, /etc/systemd/system/dmem-priority.service,
# and /etc/dmem-priority.conf. It never touches TM2119 power-control files or the
# out-of-repo archive.
#
# Running this script changes live system state; do so only with explicit user
# consent. Full dmem accounting reset needs a reboot.
set -euo pipefail

ROOT_PREFIX="${DMEM_PRIORITY_ROOT:-}"
SYSTEMCTL="${DMEM_PRIORITY_SYSTEMCTL:-systemctl}"
if [ -z "$ROOT_PREFIX" ] && [ "$(id -u)" != 0 ]; then
    exec sudo "$0" "$@"
fi

DAEMON="$ROOT_PREFIX/usr/local/sbin/dmem-priority"
LIB_DIR="$ROOT_PREFIX/usr/local/lib/dmem-priority"
OPTIMIZULINA="$LIB_DIR/optimizulina.py"
UNIT="$ROOT_PREFIX/etc/systemd/system/dmem-priority.service"
CONF="$ROOT_PREFIX/etc/dmem-priority.conf"

echo "Uninstalling dmem-priority component artifacts only:"
echo "  $DAEMON"
echo "  $OPTIMIZULINA"
echo "  $UNIT"
echo "  $CONF"

if ! "$SYSTEMCTL" disable --now dmem-priority.service; then
    echo "Warning: could not disable/stop dmem-priority.service; continuing artifact cleanup" >&2
fi
rm -f "$DAEMON" "$OPTIMIZULINA" "$UNIT" "$CONF"
rmdir "$LIB_DIR" 2>/dev/null || true
"$SYSTEMCTL" daemon-reload
echo "dmem-priority.service artifacts removed."
echo "Reboot caveat: the dmem controller chain and existing scopes'/root charges are only"
echo "fully reset by a reboot; without one the controller remains enabled (harmless accounting)."
echo "Do not reboot without user consent."
