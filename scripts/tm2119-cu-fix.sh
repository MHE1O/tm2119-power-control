#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -r "$SCRIPT_DIR/../scripts/common.sh" ]; then
    # shellcheck source=scripts/common.sh
    source "$SCRIPT_DIR/../scripts/common.sh"
elif [ -r "$SCRIPT_DIR/../lib/tm2119-power/common.sh" ]; then
    source "$SCRIPT_DIR/../lib/tm2119-power/common.sh"
elif [ -r "$SCRIPT_DIR/common.sh" ]; then
    source "$SCRIPT_DIR/common.sh"
else
    echo "tm2119-cu-fix: shared helper common.sh not found" >&2
    exit 2
fi

VULKANINFO="${TM2119_VULKANINFO:-vulkaninfo}"
PATCHED_DIR="${TM2119_RADV_PATCHED_DIR:-/usr/local/lib/tm2119-power/mesa}"
BACKUP_DIR="${TM2119_RADV_BACKUP_DIR:-/var/lib/tm2119-power/backup}"
STATE_DIR="${TM2119_RADV_STATE_DIR:-/var/lib/tm2119-power}"
FIXED_MANIFEST="${TM2119_RADV_FIXED_MANIFEST:-$STATE_DIR/fixed-radv.manifest}"
OVERRIDE_FILES="${TM2119_RADV_OVERRIDE_FILES:-/etc/environment.d/90-tm2119-radv.conf:/etc/profile.d/tm2119-radv.sh:/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json}"

fail() {
    echo "tm2119-cu-fix: $*" >&2
    exit 2
}

# Print "driver|patched|backup|arch" once for every installed RADV driver.
# The same Rembrandt topology affects the 32-bit driver used by 32-bit games
# (for example Black Mesa) just as much as the 64-bit driver.
driver_entries() {
    if [ -n "${TM2119_RADV_DRIVER:-}" ]; then
        printf '%s|%s|%s|%s\n' \
            "$TM2119_RADV_DRIVER" \
            "${TM2119_RADV_PATCHED:-$PATCHED_DIR/libvulkan_radeon.so}" \
            "${TM2119_RADV_BACKUP:-$BACKUP_DIR/libvulkan_radeon.so.stock}" \
            "64"
        return 0
    fi

    # TM2119_RADV_DRIVER_PATHS (colon-separated) overrides the scan list;
    # the multi-driver tests use it to point at sandbox fixtures.
    local driver seen=" " arch
    local -a path_list
    IFS=':' read -ra path_list <<< "${TM2119_RADV_DRIVER_PATHS:-/usr/lib64/libvulkan_radeon.so:/usr/lib/x86_64-linux-gnu/libvulkan_radeon.so:/usr/lib/libvulkan_radeon.so:/usr/lib32/libvulkan_radeon.so:/usr/lib/i386-linux-gnu/libvulkan_radeon.so}"
    for driver in "${path_list[@]}"; do
        [ -f "$driver" ] || continue
        case "$seen" in
            *" $driver "*) continue ;;
        esac
        seen="$seen$driver "

        if file -b "$driver" 2>/dev/null | grep -q 'ELF 64-bit'; then
            arch=64
            printf '%s|%s|%s|%s\n' "$driver" \
                "$PATCHED_DIR/libvulkan_radeon.so" \
                "$BACKUP_DIR/libvulkan_radeon.so.stock" "$arch"
        else
            arch=32
            printf '%s|%s|%s|%s\n' "$driver" \
                "$PATCHED_DIR/i686/libvulkan_radeon.so" \
                "$BACKUP_DIR/libvulkan_radeon.so.stock.i686" "$arch"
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

fixed_manifest_lookup() {
    local manifest="$FIXED_MANIFEST" driver="$1" path hash found=""
    if [ -f "$manifest" ]; then
        while IFS=$'\t' read -r path hash; do
            [ -n "$path" ] || continue
            if [ "$path" = "$driver" ] && [ -n "$hash" ]; then
                found="$hash"
            fi
        done <"$manifest"
    fi
    printf '%s\n' "$found"
}

fixed_manifest_record() {
    local driver="$1" hash="$2" dir tmp path old_hash
    dir="$(dirname "$FIXED_MANIFEST")"
    install -d "$dir" || return 1
    tmp="$(mktemp "$dir/.fixed-radv-manifest.XXXXXX")" || return 1
    if [ -f "$FIXED_MANIFEST" ]; then
        while IFS=$'\t' read -r path old_hash; do
            [ -n "$path" ] || continue
            [ -n "$old_hash" ] || continue
            [ "$path" = "$driver" ] && continue
            printf '%s\t%s\n' "$path" "$old_hash" >> "$tmp" || {
                rm -f "$tmp"
                return 1
            }
        done <"$FIXED_MANIFEST"
    fi
    printf '%s\t%s\n' "$driver" "$hash" >> "$tmp" || {
        rm -f "$tmp"
        return 1
    }
    chmod 0644 "$tmp" 2>/dev/null || true
    if ! mv -f "$tmp" "$FIXED_MANIFEST"; then
        rm -f "$tmp"
        return 1
    fi
}

refresh_fixed_manifest() {
    local driver="$1" current
    current="$(file_hash "$driver")"
    if [ "$(fixed_manifest_lookup "$driver")" = "$current" ]; then
        return 0
    fi
    fixed_manifest_record "$driver" "$current"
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
    MAX_POPULATED_CU=0
    MIN_GOOD_CU=0
    local count
    while IFS= read -r line; do
        [[ ! $line =~ vendorID[[:space:]]*=[[:space:]]*0x1002([[:space:]]|$) ]] || VENDOR=1
        [[ ! $line =~ deviceID[[:space:]]*=[[:space:]]*0x1681([[:space:]]|$) ]] || DEVICE=1
        [[ ! $line =~ cu_mask\[SE0\]\[SA1\][[:space:]]*=[[:space:]]*0x0([[:space:]]|$) ]] || EMPTY_SA1=1
        [[ ! $line =~ max_sa_per_se[[:space:]]*=[[:space:]]*2([[:space:]]|$) ]] || TWO_SA=1
        if [[ $line =~ cu_mask\[SE[0-9]+\]\[SA[0-9]+\][[:space:]]*=[[:space:]]*0x[0-9a-fA-F]+[[:space:]]*\(([0-9]+)\) ]]; then
            count="${BASH_REMATCH[1]}"
            if [ "$count" -gt "$MAX_POPULATED_CU" ]; then
                MAX_POPULATED_CU="$count"
            fi
        fi
        if [[ $line =~ min_good_cu_per_sa[[:space:]]*=[[:space:]]*([0-9]+) ]]; then
            MIN_GOOD_CU="${BASH_REMATCH[1]}"
        fi
    done <"$INFO"
}

affected_topology() {
    [ "$VENDOR" = 1 ] && [ "$DEVICE" = 1 ] && [ "$EMPTY_SA1" = 1 ] && [ "$TWO_SA" = 1 ]
}

# The active 64-bit driver is upstream-fixed when Mesa reports that the
# minimum good CU count matches the populated shader-array CU count (6 on
# TM2119 Rembrandt; the unfixed heuristic reports 2).
active_driver_fixed() {
    affected_topology &&
        [ "$MAX_POPULATED_CU" -gt 0 ] &&
        [ "$MIN_GOOD_CU" -eq "$MAX_POPULATED_CU" ]
}

ENTRY_DRIVER=()
ENTRY_PATCHED=()
ENTRY_BACKUP=()
ENTRY_ARCH=()

collect_driver_entries() {
    local driver patched backup arch
    ENTRY_DRIVER=()
    ENTRY_PATCHED=()
    ENTRY_BACKUP=()
    ENTRY_ARCH=()
    while IFS='|' read -r driver patched backup arch; do
        ENTRY_DRIVER+=("$driver")
        ENTRY_PATCHED+=("$patched")
        ENTRY_BACKUP+=("$backup")
        ENTRY_ARCH+=("$arch")
    done < <(driver_entries)
}

# A 32-bit driver is accepted without a manifest hash only when it is an
# unmodified package-owned file from the same build/source as a 64-bit path
# whose live probe proves the upstream fix, and it is not the legacy patched
# payload being migrated.
driver_has_package_sibling_proof() {
    local driver="$1" arch="$2" patched="$3" i other
    [ "$arch" = 32 ] || return 1
    active_driver_fixed || return 1
    if [ -f "$patched" ] && driver_is_patched "$driver" "$patched"; then
        return 1
    fi
    for ((i = 0; i < ${#ENTRY_DRIVER[@]}; i++)); do
        [ "${ENTRY_ARCH[$i]}" = 64 ] || continue
        other="${ENTRY_DRIVER[$i]}"
        [ "$other" != "$driver" ] || continue
        if package_sibling_verified "$other" "$driver"; then
            return 0
        fi
    done
    return 1
}

# Each installed driver path is classified independently. Upstream-fixed
# status comes from the recorded fixed-driver hash (any architecture), live
# active-loader evidence for the 64-bit driver, or package-sibling evidence
# for the 32-bit driver.
driver_is_fixed() {
    local driver="$1" arch="$2" patched="${3:-}" recorded current
    recorded="$(fixed_manifest_lookup "$driver")"
    if [ -n "$recorded" ]; then
        current="$(file_hash "$driver")"
        if [ "$current" = "$recorded" ]; then
            return 0
        fi
    fi
    if [ "$arch" = 64 ] && active_driver_fixed; then
        return 0
    fi
    if [ "$arch" = 32 ] && driver_has_package_sibling_proof "$driver" "$arch" "$patched"; then
        return 0
    fi
    return 1
}

# Remove legacy custom RADV payloads, pre-fix backups, manifest state, and
# legacy Vulkan override files without touching the fixed distribution
# drivers. Failures preserve recovery state where possible and are reported.
retire_legacy_artifacts() {
    local file
    local -a overrides=()
    local test_isolated=0
    if [ -n "${TM2119_RADV_DRIVER:-}" ] || [ -n "${TM2119_RADV_DRIVER_PATHS:-}" ]; then
        test_isolated=1
    fi
    if [ -n "${TM2119_RADV_OVERRIDE_FILES:-}" ]; then
        IFS=':' read -ra overrides <<< "$OVERRIDE_FILES"
    elif [ "$test_isolated" = 0 ]; then
        overrides=(
            /etc/environment.d/90-tm2119-radv.conf
            /etc/profile.d/tm2119-radv.sh
            /usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json
        )
    fi

    # Preflight override entries so a non-file entry never causes partial
    # retirement that would destroy recovery state.
    for file in "${overrides[@]}"; do
        [ -n "$file" ] || continue
        if [ -e "$file" ] && [ ! -f "$file" ] && [ ! -L "$file" ]; then
            echo "Error: cannot remove legacy RADV override $file: not a regular file; preserving legacy recovery state." >&2
            return 1
        fi
    done

    for file in "${overrides[@]}"; do
        [ -n "$file" ] || continue
        if [ -e "$file" ] || [ -L "$file" ]; then
            if ! rm -f "$file"; then
                echo "Error: failed to remove legacy RADV override $file; preserving legacy recovery state." >&2
                return 1
            fi
        fi
    done

    if [ "${TM2119_RADV_PATCHED_DIR+x}" = x ] || [ "$test_isolated" = 0 ]; then
        if [ -e "$PATCHED_DIR" ] && ! rm -rf "$PATCHED_DIR"; then
            echo "Error: failed to remove legacy RADV payload directory $PATCHED_DIR; preserving legacy recovery state." >&2
            return 1
        fi
    fi
    if [ "${TM2119_RADV_BACKUP_DIR+x}" = x ] || [ "$test_isolated" = 0 ]; then
        if [ -e "$BACKUP_DIR" ] && ! rm -rf "$BACKUP_DIR"; then
            echo "Error: failed to remove legacy RADV backup directory $BACKUP_DIR; preserving legacy recovery state." >&2
            return 1
        fi
    fi
    return 0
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

    collect_driver_entries
    local found="${#ENTRY_DRIVER[@]}" status=0 i driver patched arch
    for ((i = 0; i < found; i++)); do
        driver="${ENTRY_DRIVER[$i]}"
        patched="${ENTRY_PATCHED[$i]}"
        arch="${ENTRY_ARCH[$i]}"
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
        elif driver_is_fixed "$driver" "$arch" "$patched"; then
            echo "Healthy: upstream-fixed RADV is installed at $driver."
        elif [ ! -f "$patched" ]; then
            echo "Bug present: $driver is not patched; missing payload $patched."
            status=1
        elif driver_is_patched "$driver" "$patched"; then
            echo "Healthy: patched RADV is installed at $driver."
        else
            echo "Bug present: Rembrandt has an empty SA1, but $driver is not the patched RADV."
            status=1
        fi
    done

    [ "$found" -gt 0 ] || fail "No supported distribution RADV driver found"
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
    collect_driver_entries
    local found="${#ENTRY_DRIVER[@]}" status=0 all_fixed=1 i
    local driver patched backup arch
    local manifest driver_hash patched_hash backup_hash recorded_hash state
    for ((i = 0; i < found; i++)); do
        driver="${ENTRY_DRIVER[$i]}"
        patched="${ENTRY_PATCHED[$i]}"
        backup="${ENTRY_BACKUP[$i]}"
        arch="${ENTRY_ARCH[$i]}"
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
            continue
        fi
        if driver_is_fixed "$driver" "$arch" "$patched"; then
            if ! refresh_fixed_manifest "$driver"; then
                echo "Error: could not record verified fixed RADV hash for $driver in $FIXED_MANIFEST" >&2
                status=1
                continue
            fi
            echo "Upstream-fixed RADV is already installed at $driver; leaving it unchanged."
            continue
        fi
        all_fixed=0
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
    done

    [ "$found" -gt 0 ] || fail "No supported distribution RADV driver found"
    if [ "$status" = 0 ] && [ "$all_fixed" = 1 ]; then
        if [ -e "$PATCHED_DIR" ] || [ -e "$BACKUP_DIR" ] ||
            [ -e "${OVERRIDE_FILES%%:*}" ]; then
            echo "All installed RADV drivers are verified upstream-fixed; retiring legacy RADV artifacts."
        fi
        if ! retire_legacy_artifacts; then
            status=1
        fi
    fi
    return "$status"
}

retire_legacy() {
    if explicit_driver_missing; then
        report_driver_not_found "$TM2119_RADV_DRIVER"
        return 1
    fi
    read_topology

    collect_driver_entries
    local found="${#ENTRY_DRIVER[@]}" status=0 i driver patched arch
    for ((i = 0; i < found; i++)); do
        driver="${ENTRY_DRIVER[$i]}"
        patched="${ENTRY_PATCHED[$i]}"
        arch="${ENTRY_ARCH[$i]}"
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
        elif driver_is_fixed "$driver" "$arch" "$patched"; then
            echo "Verified upstream-fixed RADV at $driver."
        else
            echo "Error: $driver is not verified upstream-fixed; deferring legacy RADV artifact retirement." >&2
            status=1
        fi
    done

    [ "$found" -gt 0 ] || fail "No supported distribution RADV driver found"
    [ "$status" = 0 ] || return "$status"
    retire_legacy_artifacts
}

restore() {
    # Decide purely by hash per driver: never claim stock is in place
    # without proof. Aggregate failures across drivers like fix/check.
    if command -v "$VULKANINFO" >/dev/null 2>&1; then
        read_topology
    else
        VENDOR=0
        DEVICE=0
        EMPTY_SA1=0
        TWO_SA=0
        MAX_POPULATED_CU=0
        MIN_GOOD_CU=0
    fi

    collect_driver_entries
    local found="${#ENTRY_DRIVER[@]}" status=0 i driver patched backup arch
    local manifest driver_hash backup_hash patched_hash recorded_hash matches_patched
    for ((i = 0; i < found; i++)); do
        driver="${ENTRY_DRIVER[$i]}"
        patched="${ENTRY_PATCHED[$i]}"
        backup="${ENTRY_BACKUP[$i]}"
        arch="${ENTRY_ARCH[$i]}"
        if [ ! -f "$driver" ]; then
            report_driver_not_found "$driver"
            status=1
            continue
        fi
        if driver_is_fixed "$driver" "$arch" "$patched"; then
            echo "Upstream-fixed RADV is installed at $driver; no rollback needed."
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
    done

    [ "$found" -gt 0 ] || fail "No supported distribution RADV driver found"
    return "$status"
}

case "${1:-check}" in
    check|--check) check ;;
    fix|--fix) fix ;;
    restore|--restore) restore ;;
    retire-legacy|--retire-legacy) retire_legacy ;;
    *) fail "Usage: tm2119-cu-fix [check|fix|restore|retire-legacy]" ;;
esac
