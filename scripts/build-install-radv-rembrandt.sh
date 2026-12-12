#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/common.sh
source "$ROOT/scripts/common.sh"

VERSION=26.2.6
ARCHIVE_SHA256=b9436b3e1a8be76fbd4823dc884f90596ab7c6ac5e1867a305e66ffccfb31a92
UPSTREAM="https://archive.mesa3d.org/mesa-$VERSION.tar.xz"
PATCH="$ROOT/patches/mesa-rembrandt-empty-sa-ps-cu-mask.patch"
ARCHIVE="$ROOT/.build/mesa-$VERSION.tar.xz"
SOURCE="${TM2119_MESA_SOURCE:-$ROOT/.build/mesa-$VERSION}"
BUILD="${TM2119_MESA_BUILD:-$ROOT/.build/mesa-$VERSION-radv}"
# 32-bit builds use the same source tree but need a separate build directory.
BUILD_I686="${TM2119_MESA_BUILD_I686:-$BUILD-i686}"
CROSS_FILE="$ROOT/.build/mesa-i686.cross"
BUILD_I686_ENABLED="${TM2119_BUILD_I686:-auto}"
JOBS="${TM2119_JOBS:-4}"
DESTDIR="${DESTDIR:-}"
BUILD_ONLY=0
INSTALL_DEPS=0
I686_BUILT=0

for arg in "$@"; do
    case "$arg" in
        --build-only) BUILD_ONLY=1 ;;
        --install-deps) INSTALL_DEPS=1 ;;
        --no-i686) BUILD_I686_ENABLED=0 ;;
        *) fail "Unknown argument: $arg" ;;
    esac
done

if [ "$INSTALL_DEPS" = 1 ]; then
    [ "$(id -u)" = 0 ] || fail "Dependency installation requires root"
    install_mesa_build_dependencies "$(detect_package_manager)"
fi
if [ "$BUILD_ONLY" = 0 ] && [ -z "$DESTDIR" ]; then
    [ "$(id -u)" = 0 ] || fail "Run this script as root, use --build-only, or set DESTDIR for staging"
fi

install -d "$ROOT/.build"
if [ ! -f "$SOURCE/src/amd/common/ac_gpu_info.c" ]; then
    [ "$SOURCE" = "$ROOT/.build/mesa-$VERSION" ] || \
        fail "Custom TM2119_MESA_SOURCE does not contain Mesa sources: $SOURCE"
    if [ ! -f "$ARCHIVE" ]; then
        # Force IPv4: the Mesa archive CDN resets IPv6 downloads on some hosts.
        curl -4 -fL --retry 3 --retry-all-errors "$UPSTREAM" -o "$ARCHIVE"
    fi
    echo "$ARCHIVE_SHA256  $ARCHIVE" | sha256sum -c -
    tar -xJf "$ARCHIVE" -C "$ROOT/.build"
fi

if patch -s -d "$SOURCE" -p1 --dry-run < "$PATCH" >/dev/null 2>&1; then
    patch -s -d "$SOURCE" -p1 < "$PATCH"
elif patch -s -d "$SOURCE" -p1 --reverse --dry-run < "$PATCH" >/dev/null 2>&1; then
    : # The requested patch is already applied.
else
    fail "Mesa source is neither compatible with nor already patched by $PATCH"
fi

MESON_OPTIONS=(
    --buildtype=release
    -Dgallium-drivers=
    -Dvulkan-drivers=amd
    -Dplatforms=x11,wayland
    -Dllvm=disabled
    -Dvalgrind=disabled
    -Dlibunwind=disabled
    -Dbuild-tests=false
    -Dtools=
)

meson_build() {
    local dir="$1"
    shift
    if [ -f "$dir/meson-private/coredata.dat" ]; then
        meson setup --reconfigure "$dir" "$SOURCE" "${MESON_OPTIONS[@]}" "$@"
    else
        meson setup "$dir" "$SOURCE" "${MESON_OPTIONS[@]}" "$@"
    fi || return 1
    ninja -C "$dir" -j "$JOBS" || return 1
    [ -f "$dir/src/amd/vulkan/libvulkan_radeon.so" ] || return 1
}

# 32-bit games (Black Mesa's bms.exe is i386) load the i686 RADV driver, so the
# same Rembrandt correction has to be present in that build as well.
i686_pkgconfig_dir() {
    if [ -n "${TM2119_PKG_CONFIG_I686:-}" ]; then
        [ -d "$TM2119_PKG_CONFIG_I686" ] || return 1
        echo "$TM2119_PKG_CONFIG_I686"
        return 0
    fi
    local dir
    for dir in /usr/lib/pkgconfig /usr/lib/i386-linux-gnu/pkgconfig /usr/lib32/pkgconfig; do
        if [ -f "$dir/libdrm.pc" ]; then
            echo "$dir"
            return 0
        fi
    done
    return 1
}

write_cross_file() {
    cat > "$CROSS_FILE" <<'EOF'
[binaries]
c = 'gcc'
cpp = 'g++'
ar = 'ar'
strip = 'strip'
pkgconfig = 'pkg-config'

[properties]
needs_exe_wrapper = false

[host_machine]
system = 'linux'
cpu_family = 'x86'
cpu = 'i686'
endian = 'little'

[built-in options]
c_args = ['-m32']
cpp_args = ['-m32']
c_link_args = ['-m32']
cpp_link_args = ['-m32']
EOF
}

build_i686() {
    local pcdir
    if [ "$BUILD_I686_ENABLED" = 0 ]; then
        echo "Skipping 32-bit RADV build (TM2119_BUILD_I686=0)."
        return 1
    fi
    if ! pcdir="$(i686_pkgconfig_dir)"; then
        echo "Warning: no 32-bit development files were found; skipping the 32-bit RADV build." >&2
        echo "         32-bit games such as Black Mesa will keep using the stock driver." >&2
        echo "         Install the distribution's multilib development packages and rerun." >&2
        return 1
    fi

    write_cross_file
    echo "Building 32-bit RADV (pkg-config: $pcdir)"
    if ! PKG_CONFIG_LIBDIR="$pcdir:/usr/share/pkgconfig" PKG_CONFIG_PATH="$pcdir" \
        meson_build "$BUILD_I686" --cross-file "$CROSS_FILE"; then
        echo "Warning: the 32-bit RADV build failed; the 64-bit driver is still updated." >&2
        return 1
    fi
    I686_BUILT=1
    return 0
}

meson_build "$BUILD"
DRIVER="$BUILD/src/amd/vulkan/libvulkan_radeon.so"
[ -f "$DRIVER" ] || fail "Mesa build did not produce $DRIVER"

build_i686 || true
DRIVER_I686="$BUILD_I686/src/amd/vulkan/libvulkan_radeon.so"

if [ "$BUILD_ONLY" = 1 ]; then
    echo "Built patched RADV: $DRIVER"
    if [ "$I686_BUILT" = 1 ]; then
        echo "Built patched 32-bit RADV: $DRIVER_I686"
    fi
    exit 0
fi

LIB_DIR="$DESTDIR/usr/local/lib/tm2119-power/mesa"
BIN_DIR="$DESTDIR/usr/local/bin"
install -d "$LIB_DIR" "$BIN_DIR"
install -m 0755 "$DRIVER" "$LIB_DIR/libvulkan_radeon.so"
if [ "$I686_BUILT" = 1 ]; then
    install -d "$LIB_DIR/i686"
    install -m 0755 "$DRIVER_I686" "$LIB_DIR/i686/libvulkan_radeon.so"
elif [ -f "$LIB_DIR/i686/libvulkan_radeon.so" ]; then
    echo "Keeping the previously installed 32-bit RADV payload in $LIB_DIR/i686"
fi
install -m 0755 "$ROOT/scripts/tm2119-cu-fix.sh" "$BIN_DIR/tm2119-cu-fix"

if [ -z "$DESTDIR" ]; then
    rm -f /etc/environment.d/90-tm2119-radv.conf /etc/profile.d/tm2119-radv.sh \
        /usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json
    unset VK_ICD_FILENAMES VK_DRIVER_FILES
    "$BIN_DIR/tm2119-cu-fix" fix
    echo "Installed patched RADV in place; restart running games to load it."
else
    echo "Staged patched RADV and tm2119-cu-fix under $DESTDIR"
fi
