#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UUID=xiaomi-power-osd@mhe10
TARGET="$HOME/.local/share/gnome-shell/extensions/$UUID"

[ "$(id -u)" != 0 ] || { echo "Run this installer as the GNOME user, without sudo" >&2; exit 1; }
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
gnome-extensions disable xiaomi-profile-osd@mhe10 2>/dev/null || true
gnome-extensions disable tm2119-power-osd@mhe10 2>/dev/null || true
gnome-extensions disable "$UUID" 2>/dev/null || true
sleep 1
mkdir -p "$(dirname "$TARGET")"
rm -rf "$TARGET"
cp -a "$ROOT/gnome-extension/$UUID" "$TARGET"
gnome-extensions enable "$UUID"
if [ -S "$XDG_RUNTIME_DIR/bus" ]; then
    sleep 1
    expected_version="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "$TARGET/metadata.json")"
    loaded_version="$(gnome-extensions info "$UUID" | python3 -c 'import sys; print(next((line.split(":", 1)[1].strip() for line in sys.stdin if line.strip().startswith("Version:")), "unknown"))')"
    if [ "$loaded_version" != "$expected_version" ]; then
        echo "OSD installed; log out and back in to replace GNOME Shell's cached version"
    elif ! gdbus call --session --dest org.gnome.Shell --object-path /org/tm2119/PowerProfile \
        --method org.tm2119.PowerProfile.ShowProfile balanced Installer; then
        echo "OSD installed; log out and back in if GNOME Shell has not loaded it yet"
    fi
else
    echo "OSD installed; it will activate at the next GNOME login"
fi
