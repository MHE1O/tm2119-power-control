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
    local kernel headers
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
                "$headers" make gcc
            ;;
        dnf)
            dnf install -y acpica-tools python3 python3-dbus python3-gobject \
                power-profiles-daemon polkit \
                vulkan-tools "kernel-devel-$kernel" kernel-headers make gcc
            ;;
        apt)
            apt-get update
            DEBIAN_FRONTEND=noninteractive apt-get install -y \
                acpica-tools python3 python3-dbus python3-gi \
                power-profiles-daemon polkitd vulkan-tools \
                "linux-headers-$kernel" make gcc
            ;;
    esac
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
