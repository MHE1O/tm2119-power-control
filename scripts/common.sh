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
                "$headers" make gcc dkms
            ;;
        dnf)
            dnf install -y acpica-tools python3 python3-dbus python3-gobject \
                power-profiles-daemon polkit \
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
                    "linux-headers-$kernel" "$meta" make gcc dkms
            else
                DEBIAN_FRONTEND=noninteractive apt-get install -y \
                    acpica-tools python3 python3-dbus python3-gi \
                    power-profiles-daemon polkitd vulkan-tools \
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

install_mesa_build_dependencies() {
    local manager="$1"
    case "$manager" in
        pacman)
            pacman -S --needed --noconfirm base-devel meson ninja python \
                pkgconf curl ca-certificates xz patch bison flex glslang spirv-tools \
                libdrm libxcb libxshmfence libxrandr wayland wayland-protocols \
                libdisplay-info expat libelf zlib zstd
            ;;
        dnf)
            dnf install -y gcc gcc-c++ meson ninja-build python3 \
                pkgconf-pkg-config curl ca-certificates xz patch bison flex glslang \
                spirv-tools-devel libdrm-devel libxcb-devel libxshmfence-devel \
                libXrandr-devel wayland-devel wayland-protocols-devel \
                libdisplay-info-devel expat-devel elfutils-libelf-devel zlib-devel libzstd-devel
            # 32-bit games load the i686 RADV build, so build it from the same
            # patched source with the multilib development files.
            dnf install -y glibc-devel.i686 libstdc++-devel.i686 libgcc.i686 \
                libdrm-devel.i686 elfutils-libelf-devel.i686 libzstd-devel.i686 \
                zlib-ng-compat-devel.i686 expat-devel.i686 libffi-devel.i686 \
                libX11-devel.i686 libxcb-devel.i686 libXau-devel.i686 \
                libXdmcp-devel.i686 libXext-devel.i686 libXfixes-devel.i686 \
                libXrandr-devel.i686 libXrender-devel.i686 libxshmfence-devel.i686 \
                wayland-devel.i686 libdisplay-info-devel.i686 \
                vulkan-loader-devel.i686 || \
                echo "Warning: 32-bit Mesa build dependencies are unavailable; the 64-bit driver will still be built." >&2
            ;;
        apt)
            DEBIAN_FRONTEND=noninteractive apt-get install -y \
                build-essential meson ninja-build python3 pkg-config curl \
                ca-certificates xz-utils patch bison flex glslang-tools spirv-tools \
                libdrm-dev libxcb1-dev libxcb-dri3-dev libxcb-present-dev \
                libxcb-shm-dev libxcb-sync-dev libxcb-xfixes0-dev libxcb-randr0-dev \
                libx11-xcb-dev libxshmfence-dev libxrandr-dev libwayland-dev \
                wayland-protocols libdisplay-info-dev libexpat1-dev libelf-dev \
                zlib1g-dev libzstd-dev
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
