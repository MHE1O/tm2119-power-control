#!/usr/bin/env bash
# Shared distro and desktop-user helpers. This file is sourced, not executed.

fail() {
    echo "Error: $*" >&2
    exit 1
}

detect_package_manager() {
    if command -v pacman >/dev/null 2>&1; then
        echo pacman
    elif command -v dnf >/dev/null 2>&1; then
        echo dnf
    elif command -v apt-get >/dev/null 2>&1; then
        echo apt
    else
        fail "Supported package managers: pacman, dnf, and apt-get"
    fi
}

# Package ownership, build identity, and installed-payload integrity helpers.
# They only read local package-manager metadata and never modify package or
# driver state. All helpers fail closed when metadata is incomplete.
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

package_managers_available() {
    if command -v pacman >/dev/null 2>&1; then
        echo pacman
    fi
    if command -v rpm >/dev/null 2>&1; then
        echo dnf
    fi
    if command -v dpkg >/dev/null 2>&1; then
        echo apt
    fi
}

# Build/source identity for the package owning a driver path. RPM uses
# name+EVR+SOURCERPM, Debian uses source package+source version+binary
# version, and pacman uses the paired package's version+build date. Output is
# a comparable key per manager; empty output means unverifiable.
package_build_identity_spec() {
    local manager="$1" path="$2" spec="$3"
    case "$manager" in
        dnf)
            local out count name arch evr source
            out="$(rpm -qf --qf '%{NAME}\t%{ARCH}\t%{EVR}\t%{SOURCERPM}\n' "$path" 2>/dev/null || true)"
            count="$(printf '%s\n' "$out" | sed '/^[[:space:]]*$/d' | wc -l | tr -d ' ')"
            [ "$count" = 1 ] || return 1
            IFS=$'\t' read -r name arch evr source <<< "$out"
            case "$name:$arch:$evr:$source" in
                *"(none)"*|*"not owned"*) return 1 ;;
            esac
            [ -n "$name" ] && [ -n "$arch" ] && [ -n "$evr" ] && [ -n "$source" ] || return 1
            printf '%s|%s|%s\n' "$name" "$evr" "$source"
            ;;
        apt)
            local out pkg version source_pkg source_version
            out="$(dpkg-query -W -f='${Package}\t${Version}\t${source:Package}\t${source:Version}\n' "$spec" 2>/dev/null || true)"
            out="$(printf '%s\n' "$out" | sed '/^[[:space:]]*$/d')"
            [ -n "$out" ] || return 1
            [ "$(printf '%s\n' "$out" | wc -l | tr -d ' ')" = 1 ] || return 1
            IFS=$'\t' read -r pkg version source_pkg source_version <<< "$out"
            [ -n "$pkg" ] && [ -n "$version" ] && [ -n "$source_pkg" ] && [ -n "$source_version" ] || return 1
            printf '%s|%s|%s\n' "$source_pkg" "$source_version" "$version"
            ;;
        pacman)
            local info version build value line
            info="$(pacman -Qi "$spec" 2>/dev/null || true)"
            [ -n "$info" ] || return 1
            while IFS= read -r line; do
                case "$line" in
                    Version[[:space:]]*:*)
                        value="${line#*:}"
                        value="${value#"${value%%[![:space:]]*}"}"
                        version="${value%"${value##*[![:space:]]}"}"
                        ;;
                    "Build Date"*:*)
                        value="${line#*:}"
                        value="${value#"${value%%[![:space:]]*}"}"
                        build="${value%"${value##*[![:space:]]}"}"
                        ;;
                esac
            done <<< "$info"
            [ -n "${version:-}" ] && [ -n "${build:-}" ] || return 1
            printf '%s|%s\n' "$version" "$build"
            ;;
        *) return 1 ;;
    esac
}

# Verify that an installed path matches the payload digest recorded by the
# owning package. Returns non-zero when metadata is missing or the file was
# modified.
package_file_matches_payload() {
    local manager="$1" spec="$2" target="$3"
    case "$manager" in
        dnf)
            local meta fname digest expected actual
            meta="$(rpm -q --qf '[%{FILENAMES}\t%{FILEDIGESTS}\n]' "$spec" 2>/dev/null || true)"
            [ -n "$meta" ] || return 1
            expected=""
            while IFS=$'\t' read -r fname digest; do
                if [ "$fname" = "$target" ]; then
                    expected="$digest"
                    break
                fi
            done <<< "$meta"
            [ -n "$expected" ] || return 1
            case "$expected" in
                *[!0-9a-fA-F]*) return 1 ;;
            esac
            if [ "${#expected}" = 64 ]; then
                actual="$(sha256sum "$target" 2>/dev/null | cut -d' ' -f1 || true)"
            elif [ "${#expected}" = 32 ]; then
                actual="$(md5sum "$target" 2>/dev/null | cut -d' ' -f1 || true)"
            else
                return 1
            fi
            [ -n "$actual" ] && [ "$actual" = "$expected" ]
            ;;
        apt)
            local out line rc
            out="$(dpkg --verify "$spec" 2>/dev/null)" && rc=0 || rc=$?
            if [ "$rc" -ne 0 ] && [ -z "$out" ]; then
                return 1
            fi
            while IFS= read -r line; do
                [ -n "$line" ] || continue
                case "$line" in
                    *"$target") return 1 ;;
                esac
            done <<< "$out"
            return 0
            ;;
        pacman)
            local out rc line
            out="$(pacman -Qkk "$spec" 2>&1)" && rc=0 || rc=$?
            [ "$rc" -eq 0 ] || return 1
            while IFS= read -r line; do
                [ -n "$line" ] || continue
                case "$line" in
                    *"$target"*) return 1 ;;
                esac
            done <<< "$out"
            return 0
            ;;
        *) return 1 ;;
    esac
}

# Prove that two installed driver paths are unmodified package files from the
# same package build/source. Returns non-zero unless a package manager proves
# ownership, matching build identity, and payload integrity for both paths.
package_sibling_verified() {
    local path64="$1" path32="$2" manager
    local entry64 entry32 spec64 spec32 id64 id32
    while IFS= read -r manager; do
        [ -n "$manager" ] || continue
        entry64="$(package_owner "$manager" "$path64" 64)" || continue
        entry32="$(package_owner "$manager" "$path32" 32)" || continue
        IFS='|' read -r _ _ spec64 <<< "$entry64"
        IFS='|' read -r _ _ spec32 <<< "$entry32"
        [ -n "$spec64" ] && [ -n "$spec32" ] || continue
        id64="$(package_build_identity_spec "$manager" "$path64" "$spec64")" || continue
        id32="$(package_build_identity_spec "$manager" "$path32" "$spec32")" || continue
        [ -n "$id64" ] && [ "$id64" = "$id32" ] || continue
        package_file_matches_payload "$manager" "$spec64" "$path64" || continue
        package_file_matches_payload "$manager" "$spec32" "$path32" || continue
        return 0
    done < <(package_managers_available)
    return 1
}

install_runtime_dependencies() {
    local manager="$1"
    local kernel headers meta arch flavour candidate
    local -a apt_meta_candidates=()
    kernel="$(uname -r)"
    case "$manager" in
        pacman)
            case "$kernel" in
                *-lts) headers=linux-lts-headers ;;
                *-zen) headers=linux-zen-headers ;;
                *-hardened) headers=linux-hardened-headers ;;
                *) headers=linux-headers ;;
            esac
            pacman -S --needed --noconfirm acpica python python-dbus \
                python-gobject power-profiles-daemon polkit vulkan-tools \
                glib2 "$headers" make gcc dkms
            ;;
        dnf)
            dnf install -y acpica-tools python3 python3-dbus python3-gobject \
                power-profiles-daemon polkit glib2 \
                vulkan-tools "kernel-devel-$kernel" kernel-devel-matched \
                kernel-headers make gcc dkms
            ;;
        apt)
            arch="$(dpkg --print-architecture 2>/dev/null || true)"
            if [ -z "$arch" ]; then
                case "$(uname -m)" in
                    x86_64) arch=amd64 ;;
                    aarch64) arch=arm64 ;;
                    armv7l) arch=armhf ;;
                    *) arch="$(uname -m)" ;;
                esac
            fi
            flavour="${kernel##*-}"
            if [ "$flavour" = "$kernel" ] || [ -z "$flavour" ]; then
                flavour=
            fi
            for candidate in "linux-headers-$flavour" linux-headers-generic "linux-headers-$arch"; do
                [ -n "${candidate#linux-headers-}" ] || continue
                if [ "$candidate" = "linux-headers-$flavour" ] && [ -z "$flavour" ]; then
                    continue
                fi
                case " ${apt_meta_candidates[*]} " in
                    *" $candidate "*) continue ;;
                esac
                apt_meta_candidates+=("$candidate")
            done
            apt-get update
            meta=
            for candidate in "${apt_meta_candidates[@]}"; do
                if apt-cache show "$candidate" >/dev/null 2>&1; then
                    meta="$candidate"
                    break
                fi
            done
            if [ -n "$meta" ]; then
                DEBIAN_FRONTEND=noninteractive apt-get install -y \
                    acpica-tools python3 python3-dbus python3-gi \
                    power-profiles-daemon polkitd vulkan-tools \
                    libglib2.0-bin \
                    "linux-headers-$kernel" "$meta" make gcc dkms
            else
                DEBIAN_FRONTEND=noninteractive apt-get install -y \
                    acpica-tools python3 python3-dbus python3-gi \
                    power-profiles-daemon polkitd vulkan-tools \
                    libglib2.0-bin \
                    "linux-headers-$kernel" make gcc dkms
            fi
            ;;
    esac
    verify_kernel_headers "$kernel"
}

verify_kernel_headers() {
    local kernel="$1"
    [ -d "/lib/modules/$kernel/build" ] || \
        fail "Kernel build directory is missing: /lib/modules/$kernel/build; matching kernel headers are required for acpi_call"
}

install_ppd_build_dependencies() {
    local manager="$1"
    case "$manager" in
        pacman)
            pacman -S --needed --noconfirm base-devel meson ninja git pkgconf \
                glib2 polkit upower libgudev systemd
            ;;
        dnf)
            dnf install -y meson ninja-build gcc git pkgconf-pkg-config \
                glib2-devel polkit-devel upower-devel libgudev-devel systemd-devel
            ;;
        apt)
            DEBIAN_FRONTEND=noninteractive apt-get install -y \
                build-essential meson ninja-build git pkg-config libglib2.0-dev \
                libpolkit-gobject-1-dev libupower-glib-dev libgudev-1.0-dev \
                libsystemd-dev
            ;;
    esac
}

desktop_user() {
    local user=
    if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
        user="$SUDO_USER"
    elif command -v logname >/dev/null 2>&1; then
        user="$(logname 2>/dev/null || true)"
    fi
    [ -n "$user" ] && [ "$user" != root ] && id "$user" >/dev/null 2>&1 || return 1
    echo "$user"
}

recorded_desktop_user() {
    local file="${1:-${TM2119_DESKTOP_USER_FILE:-/etc/tm2119-power/desktop-user}}"
    local user=
    if [ -r "$file" ]; then
        IFS= read -r user < "$file" || true
    fi
    user="${user#"${user%%[![:space:]]*}"}"
    user="${user%"${user##*[![:space:]]}"}"
    [ -n "$user" ] && [ "$user" != root ] && id "$user" >/dev/null 2>&1 || return 1
    printf '%s\n' "$user"
}

resolve_desktop_user() {
    local file="${1:-${TM2119_DESKTOP_USER_FILE:-/etc/tm2119-power/desktop-user}}"
    local user=
    if user="$(recorded_desktop_user "$file")"; then
        printf '%s\n' "$user"
        return 0
    fi
    desktop_user
}

# Record every custom acpi_call.ko installed for a kernel, preserving entries
# from earlier kernels and the old single-path state file.
record_acpi_module() {
    local state_dir="$1"
    local module="$2"
    local list="$state_dir/acpi-call-modules"
    local legacy="$state_dir/acpi-call-module"
    local temporary
    install -d "$state_dir"
    temporary="$(mktemp "$state_dir/.acpi-call-modules.XXXXXX")"
    {
        if [ -f "$list" ]; then cat "$list"; fi
        if [ -f "$legacy" ]; then cat "$legacy"; fi
        printf '%s\n' "$module"
    } | sed '/^[[:space:]]*$/d' | sort -u > "$temporary"
    mv "$temporary" "$list"
    rm -f "$legacy"
}

read_acpi_modules() {
    local state_dir="$1"
    local list="$state_dir/acpi-call-modules"
    local legacy="$state_dir/acpi-call-module"
    {
        if [ -f "$list" ]; then cat "$list"; fi
        if [ -f "$legacy" ]; then cat "$legacy"; fi
    } | sed '/^[[:space:]]*$/d' | sort -u
}

dkms_registration_exists() {
    local name="$1"
    local version="$2"
    command -v dkms >/dev/null 2>&1 || return 1
    case "$(dkms status -m "$name" -v "$version" 2>/dev/null || true)" in
        *"$name/$version"*) return 0 ;;
    esac
    return 1
}

dkms_installed_for_kernel() {
    local name="$1"
    local version="$2"
    local kernel="$3"
    command -v dkms >/dev/null 2>&1 || return 1
    case "$(dkms status -m "$name" -v "$version" -k "$kernel" 2>/dev/null || true)" in
        *"$name/$version"*installed*) return 0 ;;
    esac
    return 1
}

other_acpi_dkms_provider() {
    command -v dkms >/dev/null 2>&1 || return 1
    local line package
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        package="${line%%[/,]*}"
        case "$package" in
            tm2119_acpi_call*|tm2119-acpi-call*) continue ;;
            acpi-call*|acpi_call*) return 0 ;;
        esac
    done < <(dkms status 2>/dev/null || true)
    return 1
}

acpi_akmods_provider() {
    local package dir
    if command -v rpm >/dev/null 2>&1; then
        for package in akmod-acpi_call akmod-acpi-call kmod-acpi_call kmod-acpi-call; do
            if rpm -q --quiet "$package" >/dev/null 2>&1; then
                return 0
            fi
        done
        case "$(rpm -qa 2>/dev/null || true)" in
            *akmod-acpi_call*|*akmod-acpi-call*|*kmod-acpi_call*|*kmod-acpi-call*) return 0 ;;
        esac
    fi
    for dir in /usr/src/akmods/acpi_call-kmod-* /usr/src/akmods/acpi-call-*; do
        if [ -d "$dir" ]; then
            return 0
        fi
    done
    return 1
}

acpi_managed_provider() {
    if other_acpi_dkms_provider; then
        echo dkms
        return 0
    fi
    if acpi_akmods_provider; then
        echo akmods
        return 0
    fi
    return 1
}

acpi_provider_module_path() {
    if command -v modinfo >/dev/null 2>&1; then
        modinfo -n acpi_call 2>/dev/null || true
    fi
}

acpi_module_is_provider_owned() {
    local path="$1"
    local provider="${2:-}"
    local provider_module="${3:-}"
    if [ -n "$provider_module" ] && [ "$path" = "$provider_module" ]; then
        return 0
    fi
    case "$provider" in
        dkms)
            case "$path" in
                /lib/modules/*/updates/dkms/acpi_call.ko) return 0 ;;
            esac
            ;;
    esac
    if command -v rpm >/dev/null 2>&1; then
        case "$(rpm -qf "$path" 2>/dev/null || true)" in
            kmod-acpi_call-*|kmod-acpi-call-*|akmod-acpi_call-*|akmod-acpi-call-*) return 0 ;;
        esac
    fi
    return 1
}

secure_boot_enabled() {
    if command -v mokutil >/dev/null 2>&1; then
        case "$(mokutil --sb-state 2>/dev/null || true)" in
            *"SecureBoot enabled"*) return 0 ;;
        esac
        return 1
    fi
    local efivar
    for efivar in /sys/firmware/efi/efivars/SecureBoot-*; do
        [ -f "$efivar" ] || continue
        [ "$(od -An -tu1 -j4 -N1 "$efivar" 2>/dev/null | tr -d ' ')" = 1 ] && return 0
    done
    return 1
}

mok_key_enrolled() {
    local key="${1:-/var/lib/dkms/mok.pub}"
    [ -f "$key" ] || return 1
    command -v mokutil >/dev/null 2>&1 || return 1
    case "$(mokutil --test-key "$key" 2>/dev/null || true)" in
        *"is already enrolled"*) return 0 ;;
    esac
    return 1
}
