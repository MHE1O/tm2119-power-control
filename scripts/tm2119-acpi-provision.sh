#!/usr/bin/env bash
# Ensure /proc/acpi/call exists before the TM2119 power-policy daemon starts.
# This helper is intentionally scoped: it never invokes a package manager and
# never runs unscoped DKMS work or initramfs regeneration.
set -euo pipefail

ACPI_CALL_PROC=/proc/acpi/call
KERNEL="$(uname -r)"
SOURCE_DIR=/usr/src/tm2119_acpi_call-1.2.2
DKMS_NAME=tm2119_acpi_call
DKMS_VERSION=1.2.2
DKMS_TREE=/var/lib/dkms
HEADER_DIR="/lib/modules/$KERNEL/build"
RUNTIME_ROOT=/run/tm2119-power/acpi-call
MOK_PUB=/var/lib/dkms/mok.pub

LAST_LOAD_ERROR=
LAST_BUILD_ERROR=
HEADER_MISSING=0
SIGNATURE_FAILURE=0

log() {
    echo "tm2119-acpi-provision: $*" >&2
}

is_signature_error() {
    case "$1" in
        *"Key was rejected"*|*"Required key not available"*|*"key not available"*|\
        *"module verification failed"*|*"PKCS#7 signature"*|*"rejected by service"*|\
        *"Loading of unsigned module"*|*"Operation not permitted"*|*"Invalid module format"*)
            return 0
            ;;
    esac
    return 1
}

call_available() {
    [ -e "$ACPI_CALL_PROC" ]
}

record_load_error() {
    LAST_LOAD_ERROR="$1"
    if is_signature_error "$1"; then
        SIGNATURE_FAILURE=1
    fi
}

load_module() {
    local module="$1" output
    if output="$(insmod "$module" 2>&1)"; then
        return 0
    fi
    record_load_error "$output"
    return 1
}

prepare_loadable_module() {
    local module="$1" target
    case "$module" in
        *.zst)
            target="$RUNTIME_ROOT/$KERNEL/acpi_call.ko"
            install -d "$RUNTIME_ROOT/$KERNEL"
            zstd -d -c "$module" > "$target"
            ;;
        *.xz)
            target="$RUNTIME_ROOT/$KERNEL/acpi_call.ko"
            install -d "$RUNTIME_ROOT/$KERNEL"
            xz -d -c "$module" > "$target"
            ;;
        *.gz)
            target="$RUNTIME_ROOT/$KERNEL/acpi_call.ko"
            install -d "$RUNTIME_ROOT/$KERNEL"
            gzip -d -c "$module" > "$target"
            ;;
        *)
            printf '%s\n' "$module"
            return 0
            ;;
    esac
    printf '%s\n' "$target"
}

if call_available; then
    exit 0
fi

# Fast path: accept an already-installed module for this kernel.
if command -v modprobe >/dev/null 2>&1; then
    if MODPROBE_OUTPUT="$(modprobe acpi_call 2>&1)"; then
        exit 0
    else
        record_load_error "$MODPROBE_OUTPUT"
    fi
fi

# Scoped DKMS path: build only the utility's module for the running kernel and
# load the resulting object directly without global DKMS actions.
if command -v dkms >/dev/null 2>&1; then
    case "$(dkms status -m "$DKMS_NAME" -v "$DKMS_VERSION" 2>/dev/null || true)" in
        *"$DKMS_NAME/$DKMS_VERSION"*)
            if DKMS_BUILD_OUTPUT="$(dkms build -m "$DKMS_NAME" -v "$DKMS_VERSION" -k "$KERNEL" 2>&1)"; then
                DKMS_MODULE="$(find "$DKMS_TREE/$DKMS_NAME/$DKMS_VERSION/$KERNEL" \
                    -type f \( -name acpi_call.ko -o -name acpi_call.ko.zst \
                    -o -name acpi_call.ko.xz -o -name acpi_call.ko.gz \) \
                    2>/dev/null | sort | head -n 1 || true)"
                if [ -n "$DKMS_MODULE" ] && [ -f "$DKMS_MODULE" ]; then
                    if LOADABLE_MODULE="$(prepare_loadable_module "$DKMS_MODULE" 2>/dev/null)" && \
                        [ -f "$LOADABLE_MODULE" ]; then
                        if load_module "$LOADABLE_MODULE"; then
                            exit 0
                        fi
                    else
                        LAST_BUILD_ERROR="Could not prepare built DKMS module from $DKMS_MODULE"
                    fi
                else
                    LAST_BUILD_ERROR="DKMS built $DKMS_NAME/$DKMS_VERSION for $KERNEL but acpi_call.ko was not found"
                fi
            else
                LAST_BUILD_ERROR="$DKMS_BUILD_OUTPUT"
            fi
            ;;
    esac
fi

# Direct compile fallback from the bundled source, using only the running
# kernel's headers and an ephemeral per-kernel runtime directory.
if [ ! -d "$HEADER_DIR" ]; then
    HEADER_MISSING=1
elif [ -f "$SOURCE_DIR/acpi_call.c" ] && [ -f "$SOURCE_DIR/Makefile" ]; then
    BUILD_DIR="$RUNTIME_ROOT/$KERNEL"
    rm -rf "$BUILD_DIR"
    install -d "$BUILD_DIR"
    cp "$SOURCE_DIR/acpi_call.c" "$SOURCE_DIR/Makefile" "$BUILD_DIR/"
    if MAKE_OUTPUT="$(make -C "$BUILD_DIR" KDIR="$HEADER_DIR" 2>&1)"; then
        if [ -f "$BUILD_DIR/acpi_call.ko" ]; then
            if load_module "$BUILD_DIR/acpi_call.ko"; then
                exit 0
            fi
        else
            LAST_BUILD_ERROR="make completed without producing $BUILD_DIR/acpi_call.ko"
        fi
    else
        LAST_BUILD_ERROR="$MAKE_OUTPUT"
    fi
else
    LAST_BUILD_ERROR="bundled acpi_call source is missing at $SOURCE_DIR"
fi

if [ "$SIGNATURE_FAILURE" -eq 1 ]; then
    log "Error: acpi_call could not be loaded for kernel $KERNEL because its module signature was rejected (Secure Boot/MOK): $LAST_LOAD_ERROR"
    log "Enroll the DKMS signing key and reboot: sudo mokutil --import $MOK_PUB"
    log "The signature/MOK failure is distinct from missing kernel headers."
    exit 1
fi

if [ "$HEADER_MISSING" -eq 1 ]; then
    log "Error: acpi_call is unavailable for kernel $KERNEL and matching kernel headers are missing: $HEADER_DIR"
    log "Install headers for kernel $KERNEL (this boot helper does not invoke a package manager)."
    exit 1
fi

log "Error: acpi_call could not be loaded for kernel $KERNEL."
[ -n "$LAST_BUILD_ERROR" ] && log "Build error: $LAST_BUILD_ERROR"
[ -n "$LAST_LOAD_ERROR" ] && log "Load error: $LAST_LOAD_ERROR"
exit 1
