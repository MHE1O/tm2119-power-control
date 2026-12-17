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

    # TM2119_RADV_DRIVER_PATHS (colon-separated) overrides the scan list;
    # the multi-driver tests use it to point at sandbox fixtures.
    local driver seen=" "
    local -a path_list
    IFS=':' read -ra path_list <<< "${TM2119_RADV_DRIVER_PATHS:-/usr/lib64/libvulkan_radeon.so:/usr/lib/x86_64-linux-gnu/libvulkan_radeon.so:/usr/lib/libvulkan_radeon.so:/usr/lib32/libvulkan_radeon.so:/usr/lib/i386-linux-gnu/libvulkan_radeon.so}"
    for driver in "${path_list[@]}"; do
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

file_hash() {
    sha256sum "$1" | cut -d' ' -f1
}

# Sidecar manifest stored next to the stock backup: each line maps an installed
# driver path to the last patched payload hash installed by this helper.
manifest_path() {
    printf '%s/tm2119-cu-fix.manifest\n' "$(dirname "$1")"
}

manifest_lookup() {
    local manifest="$1" driver="$2" path hash found=""
    if [ -f "$manifest" ]; then
        while IFS=$'\t' read -r path hash; do
            if [ "$path" = "$driver" ] && [ -n "$hash" ]; then
                found="$hash"
            fi
        done <"$manifest"
    fi
    printf '%s\n' "$found"
}

manifest_record() {
    local manifest="$1" driver="$2" hash="$3" dir tmp path old_hash
    dir="$(dirname "$manifest")"
    install -d "$dir"
    tmp="$(mktemp "$dir/.tm2119-cu-fix-manifest.XXXXXX")"
    if [ -f "$manifest" ]; then
        while IFS=$'\t' read -r path old_hash; do
            [ -n "$path" ] || continue
            [ -n "$old_hash" ] || continue
            [ "$path" = "$driver" ] && continue
            printf '%s\t%s\n' "$path" "$old_hash" >>"$tmp"
        done <"$manifest"
    fi
    printf '%s\t%s\n' "$driver" "$hash" >>"$tmp"
    if ! mv -f "$tmp" "$manifest"; then
        rm -f "$tmp"
        return 1
    fi
}

# An explicitly configured driver that does not exist is "not found", not
# "unpatched": report it before any topology/payload logic can mask that.
explicit_driver_missing() {
    [ -n "${TM2119_RADV_DRIVER:-}" ] && [ ! -f "$TM2119_RADV_DRIVER" ]
}

report_driver_not_found() {
    echo "Error: RADV driver $1 not found (configured driver path does not exist)."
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
    if explicit_driver_missing; then
        report_driver_not_found "$TM2119_RADV_DRIVER"
        return 1
    fi
    read_topology
    if ! affected_topology; then
        echo "Healthy: no Rembrandt GPU with an empty SA1 was detected."
        return 0
    fi

    local found=0 status=0 driver patched backup
    while IFS='|' read -r driver patched backup; do
        found=1
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
        elif [ ! -f "$patched" ]; then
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
    if explicit_driver_missing; then
        report_driver_not_found "$TM2119_RADV_DRIVER"
        return 1
    fi
    read_topology
    if ! affected_topology; then
        echo "No affected Rembrandt topology; leaving RADV unchanged."
        return 0
    fi

    # Process every driver, then fail if any affected driver was skipped or
    # could not be verified, even if the others were patched successfully.
    local found=0 status=0 driver patched backup
    local manifest driver_hash patched_hash backup_hash recorded_hash state
    while IFS='|' read -r driver patched backup; do
        found=1
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
            continue
        fi
        if [ ! -f "$patched" ]; then
            echo "Skipping $driver: missing payload $patched" >&2
            status=1
            continue
        fi

        manifest="$(manifest_path "$backup")"
        driver_hash="$(file_hash "$driver")"
        patched_hash="$(file_hash "$patched")"
        backup_hash=""
        [ -f "$backup" ] && backup_hash="$(file_hash "$backup")"
        recorded_hash="$(manifest_lookup "$manifest" "$driver")"

        if [ "$driver_hash" = "$patched_hash" ]; then
            if [ "$recorded_hash" != "$patched_hash" ] &&
                ! manifest_record "$manifest" "$driver" "$patched_hash"; then
                echo "Error: could not record patched RADV hash for $driver in $manifest" >&2
                status=1
                continue
            fi
            echo "Patched RADV is already installed at $driver."
            continue
        fi

        state="unknown"
        if [ -n "$backup_hash" ] && [ "$driver_hash" = "$backup_hash" ]; then
            state="stock"
        elif [ -n "$recorded_hash" ] && [ "$driver_hash" = "$recorded_hash" ]; then
            state="patched"
        elif [ -z "$backup_hash" ] && [ -z "$recorded_hash" ]; then
            # Fresh install with no rollback copy yet: the installed driver is stock.
            state="stock"
        fi

        case "$state" in
            unknown)
                echo "Error: unverifiable RADV driver state for $driver: installed hash matches neither the stock backup $backup nor a recorded patched hash; leaving the driver and stock backup untouched." >&2
                status=1
                continue
                ;;
            stock)
                # Save the stock build atomically before replacing it.
                install -d "$(dirname "$backup")"
                cp -p "$driver" "$backup.tm2119-new"
                mv "$backup.tm2119-new" "$backup"
                ;;
            patched)
                echo "Preserving existing stock backup $backup while upgrading patched RADV at $driver."
                ;;
        esac

        install -m 0755 "$patched" "$driver.tm2119-new"
        mv "$driver.tm2119-new" "$driver"
        if ! driver_is_patched "$driver" "$patched"; then
            echo "Error: Patched RADV verification failed for $driver" >&2
            status=1
            continue
        fi
        if ! manifest_record "$manifest" "$driver" "$patched_hash"; then
            echo "Error: Patched RADV installed at $driver, but recording its hash in $manifest failed" >&2
            status=1
            continue
        fi
        if [ "$state" = "patched" ]; then
            echo "Updated patched RADV at $driver; preserved stock backup: $backup"
        else
            echo "Installed patched RADV at $driver; stock backup: $backup"
        fi
    done < <(driver_entries)

    [ "$found" = 1 ] || fail "No supported distribution RADV driver found"
    return "$status"
}

restore() {
    # Decide purely by hash per driver: never claim stock is in place
    # without proof. Aggregate failures across drivers like fix/check.
    local found=0 status=0 driver patched backup
    local manifest driver_hash backup_hash patched_hash recorded_hash matches_patched
    while IFS='|' read -r driver patched backup; do
        found=1
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
            continue
        fi
        manifest="$(manifest_path "$backup")"
        driver_hash="$(file_hash "$driver")"
        backup_hash=""
        [ -f "$backup" ] && backup_hash="$(file_hash "$backup")"
        patched_hash=""
        [ -f "$patched" ] && patched_hash="$(file_hash "$patched")"
        recorded_hash="$(manifest_lookup "$manifest" "$driver")"

        if [ -n "$backup_hash" ] && [ "$driver_hash" = "$backup_hash" ] &&
            { [ -z "$patched_hash" ] || [ "$backup_hash" != "$patched_hash" ]; }; then
            echo "Stock RADV is already in place at $driver; no rollback needed."
            continue
        fi
        if [ -z "$patched_hash" ]; then
            echo "Error: stock state cannot be verified for $driver: patched payload missing at $patched and the installed driver does not match the stock backup $backup." >&2
            status=1
            continue
        fi

        matches_patched=0
        if [ "$driver_hash" = "$patched_hash" ]; then
            matches_patched=1
        fi
        if [ -n "$recorded_hash" ] && [ "$driver_hash" = "$recorded_hash" ]; then
            matches_patched=1
        fi
        if [ "$matches_patched" != 1 ]; then
            echo "Error: unverifiable RADV driver state for $driver: installed hash matches neither the stock backup $backup nor the current or recorded patched payload; stock state cannot be verified." >&2
            status=1
            continue
        fi

        # Driver matches a known patched build: roll back from the stock backup.
        if [ -z "$backup_hash" ]; then
            echo "Error: Stock RADV backup not found for $driver: $backup" >&2
            status=1
            continue
        fi
        if [ "$backup_hash" = "$patched_hash" ]; then
            echo "Error: Refusing to restore a backup that matches the patched driver for $driver" >&2
            status=1
            continue
        fi
        cp -p "$backup" "$driver.tm2119-new"
        mv "$driver.tm2119-new" "$driver"
        if [ "$(file_hash "$backup")" != "$(file_hash "$driver")" ]; then
            echo "Error: Stock RADV rollback verification failed for $driver" >&2
            status=1
            continue
        fi
        echo "Restored stock RADV at $driver from $backup"
    done < <(driver_entries)

    [ "$found" = 1 ] || fail "No supported distribution RADV driver found"
    return "$status"
}

case "${1:-check}" in
    check|--check) check ;;
    fix|--fix) fix ;;
    restore|--restore) restore ;;
    *) fail "Usage: tm2119-cu-fix [check|fix|restore]" ;;
esac
