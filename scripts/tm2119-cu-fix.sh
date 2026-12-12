#!/usr/bin/env bash
set -euo pipefail

VULKANINFO="${TM2119_VULKANINFO:-vulkaninfo}"
PATCHED_DIR="${TM2119_RADV_PATCHED_DIR:-/usr/local/lib/tm2119-power/mesa}"
BACKUP_DIR="${TM2119_RADV_BACKUP_DIR:-/var/lib/tm2119-power/backup}"

fail() {
    echo "tm2119-cu-fix: $*" >&2
    exit 2
}

# Print "driver|patched|backup" once for every installed RADV driver.
# The same Rembrandt topology affects the 32-bit driver used by 32-bit games
# (for example Black Mesa) just as much as the 64-bit driver.
driver_entries() {
    if [ -n "${TM2119_RADV_DRIVER:-}" ]; then
        printf '%s|%s|%s\n' \
            "$TM2119_RADV_DRIVER" \
            "${TM2119_RADV_PATCHED:-$PATCHED_DIR/libvulkan_radeon.so}" \
            "${TM2119_RADV_BACKUP:-$BACKUP_DIR/libvulkan_radeon.so.stock}"
        return 0
    fi

    local driver seen=" "
    for driver in \
        /usr/lib64/libvulkan_radeon.so \
        /usr/lib/x86_64-linux-gnu/libvulkan_radeon.so \
        /usr/lib/libvulkan_radeon.so \
        /usr/lib32/libvulkan_radeon.so \
        /usr/lib/i386-linux-gnu/libvulkan_radeon.so; do
        [ -f "$driver" ] || continue
        case "$seen" in
            *" $driver "*) continue ;;
        esac
        seen="$seen$driver "

        if file -b "$driver" 2>/dev/null | grep -q 'ELF 64-bit'; then
            printf '%s|%s|%s\n' "$driver" \
                "$PATCHED_DIR/libvulkan_radeon.so" \
                "$BACKUP_DIR/libvulkan_radeon.so.stock"
        else
            printf '%s|%s|%s\n' "$driver" \
                "$PATCHED_DIR/i686/libvulkan_radeon.so" \
                "$BACKUP_DIR/libvulkan_radeon.so.stock.i686"
        fi
    done
}

driver_is_patched() {
    [ -f "$2" ] && [ -f "$1" ] &&
        [ "$(sha256sum "$2" | cut -d' ' -f1)" = "$(sha256sum "$1" | cut -d' ' -f1)" ]
}

read_topology() {
    command -v "$VULKANINFO" >/dev/null 2>&1 || fail "vulkaninfo is required"
    INFO="$(mktemp)"
    trap 'rm -f "$INFO"' EXIT
    if ! env -u VK_ICD_FILENAMES -u VK_DRIVER_FILES RADV_DEBUG=info \
        "$VULKANINFO" >"$INFO" 2>&1; then
        fail "vulkaninfo could not query the GPU"
    fi

    VENDOR=0
    DEVICE=0
    EMPTY_SA1=0
    TWO_SA=0
    while IFS= read -r line; do
        [[ ! $line =~ vendorID[[:space:]]*=[[:space:]]*0x1002([[:space:]]|$) ]] || VENDOR=1
        [[ ! $line =~ deviceID[[:space:]]*=[[:space:]]*0x1681([[:space:]]|$) ]] || DEVICE=1
        [[ ! $line =~ cu_mask\[SE0\]\[SA1\][[:space:]]*=[[:space:]]*0x0([[:space:]]|$) ]] || EMPTY_SA1=1
        [[ ! $line =~ max_sa_per_se[[:space:]]*=[[:space:]]*2([[:space:]]|$) ]] || TWO_SA=1
    done <"$INFO"
}

affected_topology() {
    [ "$VENDOR" = 1 ] && [ "$DEVICE" = 1 ] && [ "$EMPTY_SA1" = 1 ] && [ "$TWO_SA" = 1 ]
}

check() {
    read_topology
    if ! affected_topology; then
        echo "Healthy: no Rembrandt GPU with an empty SA1 was detected."
        return 0
    fi

    local found=0 status=0 driver patched backup
    while IFS='|' read -r driver patched backup; do
        found=1
        if [ ! -f "$patched" ]; then
            echo "Bug present: $driver is not patched; missing payload $patched."
            status=1
        elif driver_is_patched "$driver" "$patched"; then
            echo "Healthy: patched RADV is installed at $driver."
        else
            echo "Bug present: Rembrandt has an empty SA1, but $driver is not the patched RADV."
            status=1
        fi
    done < <(driver_entries)

    [ "$found" = 1 ] || fail "No supported distribution RADV driver found"
    return "$status"
}

fix() {
    read_topology
    if ! affected_topology; then
        echo "No affected Rembrandt topology; leaving RADV unchanged."
        return 0
    fi

    local found=0 driver patched backup
    while IFS='|' read -r driver patched backup; do
        found=1
        if [ ! -f "$patched" ]; then
            echo "Skipping $driver: no patched payload at $patched" >&2
            continue
        fi
        if driver_is_patched "$driver" "$patched"; then
            echo "Patched RADV is already installed at $driver."
            continue
        fi

        # Refresh the rollback copy whenever a distro update supplies a new stock build.
        install -d "$(dirname "$backup")"
        cp -p "$driver" "$backup.tm2119-new"
        mv "$backup.tm2119-new" "$backup"
        install -m 0755 "$patched" "$driver.tm2119-new"
        mv "$driver.tm2119-new" "$driver"
        driver_is_patched "$driver" "$patched" ||
            fail "Patched RADV verification failed for $driver"
        echo "Installed patched RADV at $driver; stock backup: $backup"
    done < <(driver_entries)

    [ "$found" = 1 ] || fail "No supported distribution RADV driver found"
}

restore() {
    local found=0 driver patched backup
    while IFS='|' read -r driver patched backup; do
        found=1
        if [ ! -f "$patched" ] || ! driver_is_patched "$driver" "$patched"; then
            echo "Distribution RADV is already in place at $driver; no rollback needed."
            continue
        fi
        [ -f "$backup" ] || fail "Stock RADV backup not found for $driver: $backup"
        [ "$(sha256sum "$backup" | cut -d' ' -f1)" != "$(sha256sum "$patched" | cut -d' ' -f1)" ] ||
            fail "Refusing to restore a backup that matches the patched driver"
        cp -p "$backup" "$driver.tm2119-new"
        mv "$driver.tm2119-new" "$driver"
        [ "$(sha256sum "$backup" | cut -d' ' -f1)" = "$(sha256sum "$driver" | cut -d' ' -f1)" ] ||
            fail "Stock RADV rollback verification failed for $driver"
        echo "Restored stock RADV at $driver from $backup"
    done < <(driver_entries)

    [ "$found" = 1 ] || fail "No supported distribution RADV driver found"
}

case "${1:-check}" in
    check|--check) check ;;
    fix|--fix) fix ;;
    restore|--restore) restore ;;
    *) fail "Usage: tm2119-cu-fix [check|fix|restore]" ;;
esac
