#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/common.sh
source "$ROOT/scripts/common.sh"

VULKANINFO="${TM2119_VULKANINFO:-vulkaninfo}"
FIXED_MANIFEST="${TM2119_RADV_FIXED_MANIFEST:-/var/lib/tm2119-power/fixed-radv.manifest}"
PROVISION_TMP_PARENT="${TM2119_RADV_PROVISION_TMP:-/tmp}"
PACKAGE_MANAGER="${TM2119_PACKAGE_MANAGER:-}"

COUNT=0
DRIVER_PATH=()
DRIVER_ARCH=()
OLD_NAME=()
OLD_ARCH=()
OLD_SPEC=()
CAND_NAME=()
CAND_VERSION=()
CAND_INSTALL=()
CAND_DOWNLOAD=()
CAND_REPO_ARCH=()
CAND_DRIVER=()
CAND_HASH=()
TMP_DIR=""

cleanup() {
    if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT

file_hash() {
    sha256sum "$1" | cut -d' ' -f1
}

fixed_manifest_lookup() {
    local driver="$1" path hash found=""
    if [ -f "$FIXED_MANIFEST" ]; then
        while IFS=$'\t' read -r path hash; do
            [ -n "$path" ] || continue
            if [ "$path" = "$driver" ] && [ -n "$hash" ]; then
                found="$hash"
            fi
        done <"$FIXED_MANIFEST"
    fi
    printf '%s\n' "$found"
}

path_arch_from_file() {
    local path="$1" file_type
    file_type="$(file -b "$path" 2>/dev/null || true)"
    case "$file_type" in
        *"ELF 64-bit"*) echo 64; return 0 ;;
        *"ELF 32-bit"*) echo 32; return 0 ;;
    esac
    case "$path" in
        *lib64*|*x86_64*) echo 64 ;;
        *lib32*|*i386*|*i686*|*/usr/lib/*) echo 32 ;;
        *) echo 64 ;;
    esac
}

driver_entries() {
    local driver seen=" " arch
    local -a path_list
    if [ -n "${TM2119_RADV_DRIVER:-}" ]; then
        path_list=("$TM2119_RADV_DRIVER")
    else
        IFS=':' read -ra path_list <<< "${TM2119_RADV_DRIVER_PATHS:-/usr/lib64/libvulkan_radeon.so:/usr/lib/x86_64-linux-gnu/libvulkan_radeon.so:/usr/lib/libvulkan_radeon.so:/usr/lib32/libvulkan_radeon.so:/usr/lib/i386-linux-gnu/libvulkan_radeon.so}"
    fi
    for driver in "${path_list[@]}"; do
        [ -n "$driver" ] || continue
        [ -f "$driver" ] || continue
        case "$seen" in
            *" $driver "*) continue ;;
        esac
        seen="$seen$driver "
        if [ -n "${TM2119_RADV_DRIVER:-}" ]; then
            arch="${TM2119_RADV_DRIVER_ARCH:-64}"
            case "$arch" in
                32|i686|i386) arch=32 ;;
                *) arch=64 ;;
            esac
        else
            arch="$(path_arch_from_file "$driver")"
        fi
        printf '%s|%s\n' "$driver" "$arch"
    done
}

# Parse active RADV_DEBUG=info topology from a file into ACTIVE_* globals.
parse_active_topology() {
    local file="$1" line count
    ACTIVE_VENDOR=0
    ACTIVE_DEVICE=0
    ACTIVE_EMPTY_SA1=0
    ACTIVE_TWO_SA=0
    ACTIVE_MAX_CU=0
    ACTIVE_MIN_GOOD=0
    while IFS= read -r line; do
        [[ ! $line =~ vendorID[[:space:]]*=[[:space:]]*0x1002([[:space:]]|$) ]] || ACTIVE_VENDOR=1
        [[ ! $line =~ deviceID[[:space:]]*=[[:space:]]*0x1681([[:space:]]|$) ]] || ACTIVE_DEVICE=1
        [[ ! $line =~ cu_mask\[SE0\]\[SA1\][[:space:]]*=[[:space:]]*0x0([[:space:]]|$) ]] || ACTIVE_EMPTY_SA1=1
        [[ ! $line =~ max_sa_per_se[[:space:]]*=[[:space:]]*2([[:space:]]|$) ]] || ACTIVE_TWO_SA=1
        if [[ $line =~ cu_mask\[SE[0-9]+\]\[SA[0-9]+\][[:space:]]*=[[:space:]]*0x[0-9a-fA-F]+[[:space:]]*\(([0-9]+)\) ]]; then
            count="${BASH_REMATCH[1]}"
            if [ "$count" -gt "$ACTIVE_MAX_CU" ]; then
                ACTIVE_MAX_CU="$count"
            fi
        fi
        if [[ $line =~ min_good_cu_per_sa[[:space:]]*=[[:space:]]*([0-9]+) ]]; then
            ACTIVE_MIN_GOOD="${BASH_REMATCH[1]}"
        fi
    done <"$file"
}

active_affected_topology() {
    [ "$ACTIVE_VENDOR" = 1 ] && [ "$ACTIVE_DEVICE" = 1 ] &&
        [ "$ACTIVE_EMPTY_SA1" = 1 ] && [ "$ACTIVE_TWO_SA" = 1 ]
}

active_driver_fixed() {
    active_affected_topology &&
        [ "$ACTIVE_MAX_CU" -gt 0 ] &&
        [ "$ACTIVE_MIN_GOOD" -eq "$ACTIVE_MAX_CU" ]
}

probe_active_topology() {
    command -v "$VULKANINFO" >/dev/null 2>&1 || fail "vulkaninfo is required to verify RADV"
    local info
    info="$(mktemp)"
    if ! env -u VK_ICD_FILENAMES -u VK_DRIVER_FILES RADV_DEBUG=info \
        "$VULKANINFO" >"$info" 2>&1; then
        rm -f "$info"
        fail "vulkaninfo could not query the GPU"
    fi
    parse_active_topology "$info"
    rm -f "$info"
}

# Candidate vulkaninfo output must show the Rembrandt device with
# min_good_cu_per_sa equal to the populated shader-array CU count.
candidate_reports_fixed() {
    local file="$1" line max=0 min=0 device=0 count
    while IFS= read -r line; do
        [[ ! $line =~ deviceID[[:space:]]*=[[:space:]]*0x1681([[:space:]]|$) ]] || device=1
        if [[ $line =~ cu_mask\[SE[0-9]+\]\[SA[0-9]+\][[:space:]]*=[[:space:]]*0x[0-9a-fA-F]+[[:space:]]*\(([0-9]+)\) ]]; then
            count="${BASH_REMATCH[1]}"
            if [ "$count" -gt "$max" ]; then
                max="$count"
            fi
        fi
        if [[ $line =~ min_good_cu_per_sa[[:space:]]*=[[:space:]]*([0-9]+) ]]; then
            min="${BASH_REMATCH[1]}"
        fi
    done <"$file"
    [ "$device" = 1 ] && [ "$max" -gt 0 ] && [ "$min" -eq "$max" ]
}

scan_installed_drivers() {
    local entry path arch
    COUNT=0
    while IFS='|' read -r path arch; do
        DRIVER_PATH[$COUNT]="$path"
        DRIVER_ARCH[$COUNT]="$arch"
        COUNT=$((COUNT + 1))
    done < <(driver_entries)
    [ "$COUNT" -gt 0 ] || fail "No supported distribution RADV driver found"
}

driver_is_verified_fixed() {
    local path="$1" arch="$2" recorded current
    recorded="$(fixed_manifest_lookup "$path")"
    if [ -n "$recorded" ]; then
        current="$(file_hash "$path")"
        if [ "$current" = "$recorded" ]; then
            return 0
        fi
    fi
    if [ "$arch" = 64 ] && active_driver_fixed; then
        return 0
    fi
    return 1
}

package_owner_rpm() {
    local path="$1" out name arch
    out="$(rpm -qf --qf '%{NAME} %{ARCH}\n' "$path" 2>/dev/null | head -n1 || true)"
    [ -n "$out" ] || return 1
    read -r name arch <<< "$out"
    [ -n "$name" ] && [ -n "$arch" ] || return 1
    case "$name" in *"not owned"*|"(none)") return 1 ;; esac
    printf '%s|%s|%s\n' "$name" "$arch" "$name"
}

package_owner_dpkg() {
    local path="$1" path_arch="$2" out spec name arch
    out="$(dpkg -S "$path" 2>/dev/null | head -n1 || true)"
    [ -n "$out" ] || return 1
    spec="${out%%: *}"
    [ -n "$spec" ] || return 1
    case "$spec" in
        *:*)
            name="${spec%%:*}"
            arch="${spec#*:}"
            ;;
        *)
            name="$spec"
            if [ "$path_arch" = 64 ]; then arch=amd64; else arch=i386; fi
            spec="$name:$arch"
            ;;
    esac
    [ -n "$name" ] && [ -n "$arch" ] || return 1
    printf '%s|%s|%s\n' "$name" "$arch" "$spec"
}

package_owner_pacman() {
    local path="$1" name
    name="$(pacman -Qoq "$path" 2>/dev/null | head -n1 || true)"
    [ -n "$name" ] || return 1
    printf '%s|%s|%s\n' "$name" "any" "$name"
}

package_owner() {
    local manager="$1" path="$2" arch="$3"
    case "$manager" in
        dnf) package_owner_rpm "$path" ;;
        apt) package_owner_dpkg "$path" "$arch" ;;
        pacman) package_owner_pacman "$path" ;;
        *) return 1 ;;
    esac
}

resolve_rpm_candidate() {
    local old_name="$1" arch="$2" cand name evr repo_arch line out
    local -a names=()
    case "$old_name" in
        *-freeworld)
            names+=("${old_name%-freeworld}" "$old_name")
            ;;
        *)
            names+=("$old_name")
            ;;
    esac
    for cand in "${names[@]}"; do
        out="$(dnf repoquery --quiet --latest-limit 1 --arch "$arch" \
            --qf '%{name} %{evr} %{arch}' "$cand" 2>/dev/null || true)"
        line="$(printf '%s\n' "$out" | sed '/^[[:space:]]*$/d' | head -n1)"
        [ -n "$line" ] || continue
        read -r name evr repo_arch <<< "$line"
        [ -n "$name" ] && [ -n "$evr" ] || continue
        printf '%s\t%s\t%s\t%s\t%s\n' \
            "$name" "$evr" "$name-$evr.$repo_arch" "$name-$evr.$repo_arch" "$repo_arch"
        return 0
    done
    return 1
}

resolve_apt_candidate() {
    local spec="$1" name="$2" arch="$3" version
    version="$(apt-cache policy "$spec" 2>/dev/null |
        awk '/Candidate:/ {print $2; exit}' || true)"
    [ -n "$version" ] && [ "$version" != "(none)" ] || return 1
    printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$version" "$spec" "$spec" "$arch"
}

resolve_pacman_candidate() {
    local name="$1" version
    version="$(pacman -Si "$name" 2>/dev/null |
        awk -F': ' '/^Version/ {print $2; exit}' || true)"
    [ -n "$version" ] || return 1
    printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$version" "$name" "$name" "any"
}

check_candidate_versions() {
    local i version arch reference="" reference_desc=""
    for ((i = 0; i < COUNT; i++)); do
        version="${CAND_VERSION[$i]}"
        arch="${DRIVER_ARCH[$i]}"
        if [ -z "$reference" ]; then
            reference="$version"
            reference_desc="$arch"
        elif [ "$version" != "$reference" ]; then
            echo "Error: fixed RADV candidate build/version mismatch: $reference_desc candidate is $reference but $arch candidate is $version; refusing to replace the installed drivers." >&2
            return 1
        fi
    done
    return 0
}

download_candidate() {
    local i="$1" dest="$2" manager="$3"
    case "$manager" in
        dnf)
            dnf download --destdir "$dest" --arch "${CAND_REPO_ARCH[$i]}" \
                "${CAND_DOWNLOAD[$i]}"
            ;;
        apt)
            (cd "$dest" && apt-get download "${CAND_DOWNLOAD[$i]}")
            ;;
        pacman)
            pacman -Sw --noconfirm --cachedir "$dest" "${CAND_DOWNLOAD[$i]}"
            ;;
        *) return 1 ;;
    esac
}

extract_candidate() {
    local i="$1" pkg_dir="$2" out_dir="$3" manager="$4"
    local artifact
    case "$manager" in
        dnf)
            artifact="$(find "$pkg_dir" -maxdepth 1 -type f -name '*.rpm' | head -n1 || true)"
            [ -n "$artifact" ] || return 1
            (cd "$out_dir" && rpm2cpio "$artifact" | cpio -idm --quiet)
            ;;
        apt)
            artifact="$(find "$pkg_dir" -maxdepth 1 -type f -name '*.deb' | head -n1 || true)"
            [ -n "$artifact" ] || return 1
            dpkg-deb -x "$artifact" "$out_dir"
            ;;
        pacman)
            artifact="$(find "$pkg_dir" -maxdepth 1 -type f -name '*.pkg.tar*' | head -n1 || true)"
            [ -n "$artifact" ] || return 1
            if command -v bsdtar >/dev/null 2>&1; then
                bsdtar -xf "$artifact" -C "$out_dir"
            else
                tar --zstd -xf "$artifact" -C "$out_dir"
            fi
            ;;
        *) return 1 ;;
    esac
}

find_extracted_driver() {
    local root="$1" wanted_arch="$2" path single="" matched=""
    local -a paths=()
    while IFS= read -r path; do
        [ -n "$path" ] || continue
        paths+=("$path")
    done < <(find "$root" -type f -name 'libvulkan_radeon.so' 2>/dev/null | sort)
    [ "${#paths[@]}" -gt 0 ] || return 1
    single="${paths[0]}"
    for path in "${paths[@]}"; do
        case "$wanted_arch" in
            64)
                case "$path" in *lib64*|*x86_64*) matched="$path"; break ;; esac
                ;;
            32)
                case "$path" in *lib32*|*i386*|*i686*) matched="$path"; break ;; esac
                case "$path" in *lib64*|*x86_64*) ;; *) matched="$path"; break ;; esac
                ;;
        esac
    done
    if [ -n "$matched" ]; then
        printf '%s\n' "$matched"
    elif [ "${#paths[@]}" -eq 1 ]; then
        printf '%s\n' "$single"
    else
        return 1
    fi
}

verify_candidates() {
    local manager="$1" i arch driver info icd file_type
    TMP_DIR="$(mktemp -d "$PROVISION_TMP_PARENT/tm2119-radv-provision.XXXXXX")"
    local has_64=0

    for ((i = 0; i < COUNT; i++)); do
        arch="${DRIVER_ARCH[$i]}"
        install -d "$TMP_DIR/pkg-$i"
        if ! download_candidate "$i" "$TMP_DIR/pkg-$i" "$manager"; then
            echo "Error: failed to download fixed RADV candidate ${CAND_DOWNLOAD[$i]} for architecture $arch." >&2
            return 1
        fi
        install -d "$TMP_DIR/extract-$i"
        if ! extract_candidate "$i" "$TMP_DIR/pkg-$i" "$TMP_DIR/extract-$i" "$manager"; then
            echo "Error: failed to extract fixed RADV candidate ${CAND_DOWNLOAD[$i]} for architecture $arch." >&2
            return 1
        fi
        if ! driver="$(find_extracted_driver "$TMP_DIR/extract-$i" "$arch")"; then
            echo "Error: fixed RADV candidate ${CAND_DOWNLOAD[$i]} does not contain a libvulkan_radeon.so for architecture $arch." >&2
            return 1
        fi
        file_type="$(file -b "$driver" 2>/dev/null || true)"
        if [ "$arch" = 32 ]; then
            case "$file_type" in
                *"ELF 64-bit"*)
                    echo "Error: candidate ${CAND_DOWNLOAD[$i]} is a 64-bit driver, not a 32-bit driver." >&2
                    return 1
                    ;;
            esac
        fi
        CAND_DRIVER[$i]="$driver"
        CAND_HASH[$i]="$(file_hash "$driver")"

        if [ "$arch" = 64 ]; then
            has_64=1
            icd="$TMP_DIR/candidate-$i-icd.json"
            info="$TMP_DIR/candidate-$i-vulkaninfo.txt"
            printf '{"ICD": {"api_version": "1.4.0", "library_arch": "64", "library_path": "%s"}, "file_format_version": "1.0.1"}\n' \
                "$driver" >"$icd"
            if ! env -u VK_ICD_FILENAMES VK_DRIVER_FILES="$icd" RADV_DEBUG=info \
                "$VULKANINFO" >"$info" 2>&1; then
                echo "Error: vulkaninfo failed while verifying fixed RADV candidate ${CAND_DOWNLOAD[$i]}." >&2
                return 1
            fi
            if ! candidate_reports_fixed "$info"; then
                echo "Error: candidate ${CAND_DOWNLOAD[$i]} does not report upstream-fixed Rembrandt behavior (min_good_cu_per_sa must match the populated SA CU count); refusing to replace the installed driver." >&2
                return 1
            fi
        fi
    done

    if [ "$has_64" = 0 ]; then
        echo "Error: no installed 64-bit RADV driver path is available for sandbox verification." >&2
        return 1
    fi
    return 0
}

perform_dnf_transaction() {
    local i old new key
    local -A done=()
    for ((i = 0; i < COUNT; i++)); do
        old="${OLD_NAME[$i]}"
        new="${CAND_NAME[$i]}"
        if [ "$old" != "$new" ]; then
            key="swap:$old|$new"
            if [ -z "${done[$key]:-}" ]; then
                echo "Swapping conflicting RADV provider package $old for $new."
                if ! dnf swap -y "$old" "$new"; then
                    echo "Error: package swap failed for $old -> $new; legacy recovery state left unchanged." >&2
                    return 1
                fi
                done[$key]=1
            fi
        else
            key="install:${CAND_INSTALL[$i]}"
            if [ -z "${done[$key]:-}" ]; then
                echo "Installing fixed RADV candidate ${CAND_INSTALL[$i]}."
                if ! dnf install -y "${CAND_INSTALL[$i]}"; then
                    echo "Error: package installation failed for ${CAND_INSTALL[$i]}; legacy recovery state left unchanged." >&2
                    return 1
                fi
                done[$key]=1
            fi
        fi
    done
    return 0
}

perform_transaction_for_manager() {
    local manager="$1" i key old new spec
    local -A done=()
    case "$manager" in
        dnf)
            perform_dnf_transaction
            return $?
            ;;
        apt)
            for ((i = 0; i < COUNT; i++)); do
                spec="${OLD_SPEC[$i]}"
                key="install:$spec"
                if [ -z "${done[$key]:-}" ]; then
                    echo "Installing fixed RADV candidate for $spec."
                    if ! DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade "$spec"; then
                        echo "Error: package installation failed for $spec; legacy recovery state left unchanged." >&2
                        return 1
                    fi
                    done[$key]=1
                fi
            done
            ;;
        pacman)
            for ((i = 0; i < COUNT; i++)); do
                spec="${CAND_NAME[$i]}"
                key="install:$spec"
                if [ -z "${done[$key]:-}" ]; then
                    echo "Installing fixed RADV candidate $spec."
                    if ! pacman -S --noconfirm --needed "$spec"; then
                        echo "Error: package installation failed for $spec; legacy recovery state left unchanged." >&2
                        return 1
                    fi
                    done[$key]=1
                fi
            done
            ;;
        *) return 1 ;;
    esac
}

post_verify_and_record() {
    local i path actual tmp manifest_dir
    manifest_dir="$(dirname "$FIXED_MANIFEST")"
    if ! install -d "$manifest_dir"; then
        echo "Error: could not create fixed RADV state directory $manifest_dir." >&2
        return 1
    fi
    tmp="$(mktemp "$manifest_dir/.fixed-radv-manifest.XXXXXX")" || return 1
    : >"$tmp" || { rm -f "$tmp"; return 1; }

    for ((i = 0; i < COUNT; i++)); do
        path="${DRIVER_PATH[$i]}"
        if [ ! -f "$path" ]; then
            echo "Error: post-provision verification failed: installed RADV driver $path is missing." >&2
            rm -f "$tmp"
            return 1
        fi
        actual="$(file_hash "$path")"
        if [ "$actual" != "${CAND_HASH[$i]}" ]; then
            echo "Error: post-provision verification failed for $path: installed hash $actual does not match sandbox-verified fixed candidate hash ${CAND_HASH[$i]}." >&2
            rm -f "$tmp"
            return 1
        fi
        printf '%s\t%s\n' "$path" "$actual" >>"$tmp" || { rm -f "$tmp"; return 1; }
    done

    chmod 0644 "$tmp" 2>/dev/null || true
    if ! mv -f "$tmp" "$FIXED_MANIFEST"; then
        rm -f "$tmp"
        echo "Error: could not record verified fixed RADV hashes in $FIXED_MANIFEST." >&2
        return 1
    fi
    echo "Recorded verified fixed RADV driver hashes in $FIXED_MANIFEST."
}

main() {
    local manager="$1" i entry name arch spec all_fixed=1 out resolved

    probe_active_topology
    if ! active_affected_topology; then
        echo "No affected Rembrandt topology detected; skipping RADV provisioning."
        return 0
    fi

    scan_installed_drivers

    for ((i = 0; i < COUNT; i++)); do
        if ! driver_is_verified_fixed "${DRIVER_PATH[$i]}" "${DRIVER_ARCH[$i]}"; then
            all_fixed=0
        fi
    done
    if [ "$all_fixed" = 1 ]; then
        echo "All installed RADV driver paths are already verified upstream-fixed; leaving driver packages unchanged."
        return 0
    fi

    if [ -z "$manager" ]; then
        manager="$(detect_package_manager)"
    fi

    for ((i = 0; i < COUNT; i++)); do
        if ! entry="$(package_owner "$manager" "${DRIVER_PATH[$i]}" "${DRIVER_ARCH[$i]}")"; then
            echo "Error: could not determine the package owning ${DRIVER_PATH[$i]} using $manager; leaving the current driver and legacy recovery state unchanged." >&2
            return 1
        fi
        IFS='|' read -r name arch spec <<< "$entry"
        OLD_NAME[$i]="$name"
        OLD_ARCH[$i]="$arch"
        OLD_SPEC[$i]="$spec"

        case "$manager" in
            dnf) resolved="$(resolve_rpm_candidate "$name" "$arch" || true)" ;;
            apt) resolved="$(resolve_apt_candidate "$spec" "$name" "$arch" || true)" ;;
            pacman) resolved="$(resolve_pacman_candidate "$name" || true)" ;;
            *) resolved="" ;;
        esac
        if [ -z "$resolved" ]; then
            echo "Error: no fixed distribution RADV candidate package is available for installed provider $name (architecture $arch). Enable or update a repository that provides a fixed Mesa RADV build and rerun install.sh; no Mesa source-build fallback is used, and the current driver and legacy recovery state were left unchanged." >&2
            return 1
        fi
        local c_name c_version c_install c_download c_repo_arch
        IFS=$'\t' read -r c_name c_version c_install c_download c_repo_arch <<< "$resolved"
        CAND_NAME[$i]="$c_name"
        CAND_VERSION[$i]="$c_version"
        CAND_INSTALL[$i]="$c_install"
        CAND_DOWNLOAD[$i]="$c_download"
        CAND_REPO_ARCH[$i]="$c_repo_arch"
    done

    if ! check_candidate_versions; then
        echo "Error: candidate verification failed; the current driver and legacy recovery state were left unchanged." >&2
        return 1
    fi
    if ! verify_candidates "$manager"; then
        echo "Error: candidate sandbox verification failed; the current driver and legacy recovery state were left unchanged." >&2
        return 1
    fi

    if ! perform_transaction_for_manager "$manager"; then
        return 1
    fi
    if ! post_verify_and_record; then
        echo "Error: post-provision verification failed; legacy recovery state was preserved for retry." >&2
        return 1
    fi
    echo "Fixed distribution RADV drivers provisioned and verified for every installed driver path."
}

main "$PACKAGE_MANAGER"
