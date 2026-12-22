#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UUID=xiaomi-power-osd@mhe10
EXT_SOURCE="$ROOT/gnome-extension/$UUID"
TARGET="$HOME/.local/share/gnome-shell/extensions/$UUID"
TARGET_PARENT="$(dirname "$TARGET")"

[ "$(id -u)" != 0 ] || { echo "Run this installer as the GNOME user, without sudo" >&2; exit 1; }
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"

gnome-extensions disable xiaomi-profile-osd@mhe10 2>/dev/null || true
gnome-extensions disable "$UUID" 2>/dev/null || true

mkdir -p "$TARGET_PARENT"
STAGE="$(mktemp -d "$TARGET_PARENT/.$UUID.stage.XXXXXX")"
BACKUP="$TARGET_PARENT/.$UUID.backup.$$"
SUCCESS=0
cleanup() {
    rm -rf "$STAGE"
    if [ "$SUCCESS" -eq 1 ]; then
        rm -rf "$BACKUP"
    fi
}
trap cleanup EXIT

fail_stage() {
    echo "Error: $1" >&2
    if [ -d "$TARGET" ]; then
        gnome-extensions enable "$UUID" >/dev/null 2>&1 || true
    fi
    exit 1
}

if [ ! -d "$EXT_SOURCE" ]; then
    fail_stage "extension source directory is missing: $EXT_SOURCE"
fi
if ! cp -a "$EXT_SOURCE/." "$STAGE/"; then
    fail_stage "failed to stage $UUID extension files; previous extension preserved"
fi
if [ ! -d "$STAGE/schemas" ]; then
    fail_stage "staged $UUID extension is missing its schemas directory; previous extension preserved"
fi
if ! glib-compile-schemas "$STAGE/schemas"; then
    fail_stage "failed to compile the $UUID settings schema; previous extension preserved"
fi
if [ ! -f "$STAGE/schemas/gschemas.compiled" ]; then
    fail_stage "schema compilation produced no gschemas.compiled; previous extension preserved"
fi

HAS_BACKUP=0
if [ -e "$TARGET" ]; then
    rm -rf "$BACKUP"
    if ! mv "$TARGET" "$BACKUP"; then
        fail_stage "failed to preserve the previous $UUID extension"
    fi
    HAS_BACKUP=1
fi

if ! mv "$STAGE" "$TARGET"; then
    rm -rf "$TARGET" 2>/dev/null || true
    if [ "$HAS_BACKUP" -eq 1 ]; then
        if mv "$BACKUP" "$TARGET"; then
            HAS_BACKUP=0
        else
            echo "Error: failed to restore the previous $UUID extension from $BACKUP" >&2
            exit 1
        fi
    fi
    fail_stage "failed to move the staged $UUID extension into place"
fi
SUCCESS=1

ENABLE_FAILED=0
if ! gnome-extensions enable "$UUID"; then
    echo "Warning: GNOME Shell could not enable $UUID yet" >&2
    ENABLE_FAILED=1
fi

if [ -S "$XDG_RUNTIME_DIR/bus" ]; then
    sleep 1
    if [ "$ENABLE_FAILED" -eq 1 ]; then
        echo "UI installed; log out and back in so GNOME Shell loads and enables the extension"
    elif ! gdbus call --session --dest org.gnome.Shell --object-path /org/tm2119/PowerProfile \
        --method org.tm2119.PowerProfile.ShowProfile balanced Installer; then
        echo "UI installed; log out and back in if GNOME Shell has not loaded it yet"
    else
        INTROSPECT="$(gdbus introspect --session --dest org.gnome.Shell \
            --object-path /org/tm2119/PowerProfile 2>/dev/null || true)"
        HAVE_FOCUSED=0
        case "$INTROSPECT" in
            *GetFocusedWindowState*) HAVE_FOCUSED=1 ;;
        esac
        if [ "$HAVE_FOCUSED" -eq 1 ]; then
            if ! gdbus call --session --dest org.gnome.Shell \
                --object-path /org/tm2119/PowerProfile \
                --method org.tm2119.PowerProfile.GetFocusedWindowState >/dev/null 2>&1; then
                HAVE_FOCUSED=0
            fi
        fi
        UI_VERSION="$(gdbus call --session --dest org.gnome.Shell \
            --object-path /org/tm2119/PowerProfile \
            --method org.tm2119.PowerProfile.GetUiVersion 2>/dev/null || true)"
        HAVE_UI_VERSION=0
        case "$UI_VERSION" in
            *"'2'"*|*\"2\"*|*"(2)"*) HAVE_UI_VERSION=1 ;;
        esac
        if [ "$HAVE_FOCUSED" -eq 0 ] || [ "$HAVE_UI_VERSION" -eq 0 ]; then
            echo "UI installed and extension enabled; log out and back in so GNOME Shell loads the updated top-bar UI and sensor (GetFocusedWindowState/GetUiVersion)"
        fi
    fi
else
    echo "UI installed; it will activate at the next GNOME login"
fi
