"""Managed battery side effects with saved-state restoration."""

from __future__ import annotations

import glob
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .desktop import DesktopSession, desktop_sessions, run_as_desktop

LOG = logging.getLogger("tm2119-power")

MODE_RE = re.compile(r"^(\d+)x(\d+)@([0-9.]+)$")
MODE_TOKEN_RE = re.compile(r"\b(\d+x\d+@[0-9.]+)\b")
XRAY_UNIT = "xray-failover.timer"
XRAY_DROPIN_NAME = "50-tm2119-battery.conf"
PROTECTED_USB_IDS = frozenset({"343c:0000"})
GPU_DPM_LEVEL_GLOB = "/sys/class/drm/card*/device/power_dpm_force_performance_level"


def discover_gpu_dpm_paths() -> tuple[str, ...]:
    override = os.environ.get("TM2119_GPU_DPM_PATHS")
    if override is not None:
        return tuple(path for path in override.split(":") if path)
    return tuple(sorted(glob.glob(GPU_DPM_LEVEL_GLOB)))


def restore_forced_low_gpu_dpm(paths=(), logger=LOG) -> bool:
    restored = False
    for raw_path in paths:
        path = Path(raw_path)
        try:
            if path.read_text(encoding="utf-8").strip() != "low":
                continue
            path.write_text("auto", encoding="utf-8")
            restored = True
            logger.info(
                "Restored GPU DPM level on %s from low to auto", path
            )
        except OSError as error:
            logger.warning(
                "Could not restore GPU DPM level on %s: %s", path, error
            )
    return restored


class SideEffectError(RuntimeError):
    pass


class DesktopUnavailable(RuntimeError):
    pass


# ----------------------------------------------------------------------
# Display refresh via gdctl
# ----------------------------------------------------------------------
def parse_mode(mode: str):
    match = MODE_RE.match(mode)
    if not match:
        return None
    width, height, refresh = match.groups()
    return int(width), int(height), float(refresh)


def parse_gdctl_show(output: str) -> dict:
    connector = None
    current_mode = None
    modes: list[str] = []
    layout = {
        "scale": None,
        "transform": "normal",
        "x": 0,
        "y": 0,
        "primary": False,
    }
    monitor_lines: list[str] = []
    logical_lines: list[str] = []
    section = None
    for line in output.splitlines():
        stripped = line.strip()
        if stripped == "Monitors:":
            section = "monitors"
            continue
        if stripped == "Logical monitors:":
            section = "logical"
            continue
        if section == "monitors":
            monitor_lines.append(line)
        elif section == "logical":
            logical_lines.append(line)

    header_re = re.compile(r"Monitor\s+(\S+)")
    monitor_blocks: list[list[str]] = []
    block = None
    for line in monitor_lines:
        if header_re.search(line):
            block = [line]
            monitor_blocks.append(block)
        elif block is not None:
            block.append(line)

    builtin_block = None
    for candidate in monitor_blocks:
        header = candidate[0]
        match = header_re.search(header)
        if match and "(Built-in display)" in header:
            connector = match.group(1)
            builtin_block = candidate
            break

    if builtin_block is not None:
        for index, line in enumerate(builtin_block):
            if "Current mode" in line:
                tail = line.split("Current mode", 1)[1]
                token = MODE_TOKEN_RE.search(tail)
                if token:
                    current_mode = token.group(1)
                else:
                    for following in builtin_block[index + 1:index + 4]:
                        token = MODE_TOKEN_RE.search(following)
                        if token:
                            current_mode = token.group(1)
                            break
                if current_mode:
                    break
        for line in builtin_block:
            for token in MODE_TOKEN_RE.finditer(line):
                if token.group(1) not in modes:
                    modes.append(token.group(1))

    if connector is not None:
        logical_header_re = re.compile(r"Logical monitor\s+#")
        logical_blocks: list[list[str]] = []
        block = None
        for line in logical_lines:
            if logical_header_re.search(line):
                block = [line]
                logical_blocks.append(block)
            elif block is not None:
                block.append(line)
        connector_re = re.compile(
            rf"(?<![\w-]){re.escape(connector)}(?![\w-])"
        )
        for candidate in logical_blocks:
            if not any(connector_re.search(line) for line in candidate):
                continue
            for line in candidate:
                match = re.search(r"Position:\s*\((-?\d+),\s*(-?\d+)\)", line)
                if match:
                    layout["x"] = int(match.group(1))
                    layout["y"] = int(match.group(2))
                match = re.search(r"Scale:\s*([0-9.]+)", line)
                if match:
                    layout["scale"] = match.group(1)
                match = re.search(r"Transform:\s*(\S+)", line)
                if match:
                    layout["transform"] = match.group(1)
                match = re.search(r"Primary:\s*(yes|no)", line)
                if match:
                    layout["primary"] = match.group(1) == "yes"
            break

    return {
        "connector": connector,
        "current_mode": current_mode,
        "modes": modes,
        "layout": layout,
    }


def choose_same_resolution_60hz(current_mode: str, modes) -> str | None:
    parsed = parse_mode(current_mode) if current_mode else None
    if not parsed:
        return None
    width, height, _ = parsed
    candidates = []
    for mode in modes:
        info = parse_mode(mode)
        if not info:
            continue
        m_width, m_height, refresh = info
        if m_width != width or m_height != height:
            continue
        if 59.0 <= refresh <= 61.0:
            candidates.append((abs(refresh - 60.0), mode))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


def build_gdctl_set_args(connector: str, mode: str, layout: dict | None) -> list[str]:
    args = [
        "set", "--logical-monitor",
        "--monitor", connector,
        "--mode", mode,
    ]
    layout = layout or {}
    if layout.get("scale") is not None:
        args.extend(["--scale", str(layout["scale"])])
    if layout.get("transform"):
        args.extend(["--transform", str(layout["transform"])])
    if layout.get("x") is not None:
        args.extend(["--x", str(layout["x"])])
    if layout.get("y") is not None:
        args.extend(["--y", str(layout["y"])])
    if layout.get("primary"):
        args.append("--primary")
    return args


class SystemdRunner:
    def __init__(self, command="systemctl"):
        self.command = command

    def run(self, args: list[str], timeout: float = 10):
        return subprocess.run(
            [self.command, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )


class GdctlRunner:
    def __init__(self, command="gdctl", uid=None):
        self.command = command
        self.uid = uid

    def run(self, args: list[str], timeout: float = 10):
        sessions = desktop_sessions(self.uid)
        if not sessions:
            raise DesktopUnavailable("no GNOME desktop session available")
        return run_as_desktop(
            [self.command, *args],
            session=sessions[0],
            timeout=timeout,
        )


class RefreshController:
    KEY = "refresh"

    def __init__(self, runner, store, logger=LOG):
        self.runner = runner
        self.store = store
        self.log = logger
        self.pending = False
        self._settled_inputs = None
        self._status = {
            "enabled": True,
            "active": False,
            "pending": False,
            "connector": None,
            "current_mode": None,
            "target_mode": None,
            "prior_mode": None,
            "error": None,
        }

    def _run_ok(self, args: list[str]):
        try:
            result = self.runner.run(args)
        except FileNotFoundError as error:
            raise SideEffectError(f"gdctl not available: {error}") from error
        except (OSError, subprocess.SubprocessError) as error:
            raise DesktopUnavailable(str(error)) from error
        if getattr(result, "returncode", 1) != 0:
            stderr = (getattr(result, "stderr", "") or "").strip()
            raise DesktopUnavailable(stderr or f"gdctl exited with {result.returncode}")
        return result

    def discover(self) -> dict:
        show = self._run_ok(["show"])
        modes = self._run_ok(["show", "--modes"])
        parsed = parse_gdctl_show(getattr(show, "stdout", "") or "")
        mode_output = getattr(modes, "stdout", "") or ""
        modes_output_parsed = parse_gdctl_show(mode_output)
        all_modes = list(parsed["modes"])
        for mode in modes_output_parsed["modes"]:
            if mode not in all_modes:
                all_modes.append(mode)
        if all_modes:
            parsed["modes"] = all_modes
        if parsed["current_mode"] is None:
            parsed["current_mode"] = modes_output_parsed["current_mode"]
        if not parsed["connector"]:
            parsed["connector"] = modes_output_parsed["connector"]
        if parsed["layout"].get("scale") is None:
            parsed["layout"] = modes_output_parsed["layout"]
        return parsed

    def _apply(self, connector: str, mode: str, layout: dict) -> None:
        self._run_ok(build_gdctl_set_args(connector, mode, layout))

    def reconcile(self, on_battery: bool, enabled: bool) -> dict:
        inputs = (bool(on_battery), bool(enabled))
        self._status["enabled"] = bool(enabled)
        if self._settled_inputs == inputs and not self.pending:
            return self.status()
        stored = self.store.load().get(self.KEY)
        state = stored if isinstance(stored, dict) else {}
        active = bool(state.get("active"))

        if on_battery and enabled:
            if active and state.get("connector") and state.get("target_mode"):
                # Verify on service start/transition; ordinary reconciles of
                # the same state do not spawn gdctl again.
                try:
                    info = self.discover()
                    if info.get("current_mode") != state["target_mode"]:
                        layout = state.get("layout") or info.get("layout") or {}
                        self._apply(state["connector"], state["target_mode"], layout)
                except (DesktopUnavailable, SideEffectError) as error:
                    self._fail(f"refresh apply failed: {error}")
                    return self.status()
                self.pending = False
                self._settled_inputs = inputs
                self._status.update({
                    "active": True,
                    "pending": False,
                    "error": None,
                    "connector": state["connector"],
                    "current_mode": state["target_mode"],
                    "target_mode": state["target_mode"],
                    "prior_mode": state.get("prior_mode"),
                })
                return self.status()

            try:
                info = self.discover()
            except (DesktopUnavailable, SideEffectError) as error:
                self._fail(f"refresh discovery failed: {error}")
                return self.status()
            connector = info.get("connector")
            current_mode = info.get("current_mode")
            if not connector or not current_mode:
                self._fail("refresh discovery found no built-in panel/current mode")
                self.pending = False
                self._status["error"] = "no built-in panel mode"
                return self.status()
            target = choose_same_resolution_60hz(current_mode, info.get("modes", []))
            if not target:
                self.log.warning(
                    "No same-resolution 60 Hz mode for %s (%s); skipping refresh management",
                    connector,
                    current_mode,
                )
                self.pending = False
                self._settled_inputs = inputs
                self._status.update({
                    "active": False,
                    "pending": False,
                    "connector": connector,
                    "current_mode": current_mode,
                    "target_mode": None,
                    "prior_mode": None,
                    "error": "no 60 Hz equivalent mode",
                })
                return self.status()
            if current_mode == target:
                self.pending = False
                self._settled_inputs = inputs
                self._status.update({
                    "active": False,
                    "pending": False,
                    "connector": connector,
                    "current_mode": current_mode,
                    "target_mode": target,
                    "prior_mode": current_mode,
                    "error": None,
                })
                return self.status()
            layout = info.get("layout") or {}
            try:
                self._apply(connector, target, layout)
            except (DesktopUnavailable, SideEffectError) as error:
                self._fail(f"refresh apply failed: {error}")
                return self.status()
            record = {
                "active": True,
                "connector": connector,
                "prior_mode": current_mode,
                "target_mode": target,
                "layout": layout,
            }
            self.store.update(**{self.KEY: record})
            self.pending = False
            self._settled_inputs = inputs
            self._status.update({
                "active": True,
                "pending": False,
                "connector": connector,
                "current_mode": target,
                "target_mode": target,
                "prior_mode": current_mode,
                "error": None,
            })
            return self.status()

        # AC, automatic policy disabled, or stop: restore prior mode.
        if active:
            try:
                connector = state.get("connector")
                prior_mode = state.get("prior_mode")
                if connector and prior_mode:
                    self._apply(connector, prior_mode, state.get("layout") or {})
                self.store.remove(self.KEY)
            except (DesktopUnavailable, SideEffectError) as error:
                self._fail(f"refresh restore failed: {error}")
                return self.status()
            self.pending = False
            self._status.update({
                "active": False,
                "pending": False,
                "connector": connector,
                "current_mode": prior_mode,
                "target_mode": None,
                "prior_mode": prior_mode,
                "error": None,
            })
        else:
            self.pending = False
            self._status.update({
                "active": False,
                "pending": False,
                "error": None,
            })
        self._settled_inputs = inputs
        return self.status()

    def _fail(self, message: str) -> None:
        self.log.warning("%s; will retry", message)
        self.pending = True
        self._status.update({"pending": True, "error": message})
        self._settled_inputs = None

    def restore_saved_state(self) -> bool:
        stored = self.store.load().get(self.KEY)
        if not isinstance(stored, dict):
            return False
        try:
            if stored.get("active") and stored.get("connector") and stored.get("prior_mode"):
                self._apply(
                    stored["connector"],
                    stored["prior_mode"],
                    stored.get("layout") or {},
                )
            self.store.remove(self.KEY)
        except (DesktopUnavailable, SideEffectError, OSError) as error:
            self.log.warning(
                "Cannot restore saved display refresh mode: %s; keeping state",
                error,
            )
            return False
        return True

    def status(self) -> dict:
        return {**self._status, "pending": self.pending}


# ----------------------------------------------------------------------
# Brightness cap
# ----------------------------------------------------------------------
class BrightnessController:
    KEY = "brightness"

    def __init__(self, store, sysfs_root=None, logger=LOG):
        self.store = store
        self.sysfs_root = Path(
            sysfs_root
            or os.environ.get("TM2119_BACKLIGHT_DIR", "/sys/class/backlight")
        )
        self.log = logger
        self.pending = False
        self._settled_inputs = None
        self._status = {
            "enabled": False,
            "percent": 80,
            "active": False,
            "devices": {},
            "pending": False,
            "error": None,
        }

    def _devices(self):
        try:
            entries = sorted(self.sysfs_root.iterdir())
        except OSError:
            return []
        devices = []
        for entry in entries:
            brightness = entry / "brightness"
            maximum = entry / "max_brightness"
            if entry.is_dir() and brightness.is_file() and maximum.is_file():
                devices.append((entry.name, brightness, maximum))
        return devices

    @staticmethod
    def _read_int(path: Path) -> int:
        return int(path.read_text(encoding="ascii").strip())

    def reconcile(self, on_battery: bool, enabled: bool, percent: int) -> dict:
        inputs = (bool(on_battery), bool(enabled), int(percent))
        self._status.update({"enabled": bool(enabled), "percent": int(percent)})
        if self._settled_inputs == inputs and not self.pending:
            return self.status()
        self.pending = False
        stored = self.store.load()
        section = stored.get(self.KEY)
        if not isinstance(section, dict):
            section = {}
        entries = section.get("devices")
        if not isinstance(entries, dict):
            entries = {}

        if on_battery and enabled:
            changed = False
            error_message = None
            for name, brightness_path, max_path in self._devices():
                try:
                    maximum = self._read_int(max_path)
                    current = self._read_int(brightness_path)
                except (OSError, ValueError) as error:
                    self.log.warning("Cannot read backlight %s: %s", name, error)
                    self.pending = True
                    error_message = f"cannot read backlight {name}: {error}"
                    continue
                if maximum <= 0:
                    continue
                cap = max(1, (maximum * int(percent)) // 100)
                entry = entries.get(name)
                try:
                    if isinstance(entry, dict) and entry.get("active"):
                        if current > cap:
                            brightness_path.write_text(f"{cap}\n", encoding="ascii")
                            entry["target"] = cap
                            changed = True
                        continue
                    if current > cap:
                        brightness_path.write_text(f"{cap}\n", encoding="ascii")
                        entries[name] = {
                            "active": True,
                            "prior": current,
                            "target": cap,
                            "max": maximum,
                            "percent": int(percent),
                        }
                        changed = True
                except OSError as error:
                    self.log.warning("Cannot cap backlight %s: %s", name, error)
                    self.pending = True
                    error_message = f"cannot cap backlight {name}: {error}"
                    continue
            if changed:
                self.store.update(**{self.KEY: {"devices": entries}})
            self._status["devices"] = dict(entries)
            self._status["active"] = bool(entries)
            self._status["error"] = error_message if self.pending else None
            if not self.pending:
                self._settled_inputs = inputs
            return self.status()

        # Restore prior brightness without clobbering user changes below cap.
        remaining = dict(entries)
        failed = False
        for name, entry in list(entries.items()):
            if not isinstance(entry, dict) or not entry.get("active"):
                remaining.pop(name, None)
                continue
            brightness_path = self.sysfs_root / name / "brightness"
            if not brightness_path.is_file():
                remaining.pop(name, None)
                continue
            try:
                current = self._read_int(brightness_path)
                target = int(entry.get("target", 0))
                prior = int(entry["prior"])
                if current == target:
                    brightness_path.write_text(f"{prior}\n", encoding="ascii")
                # If the user changed brightness below the cap, leave it alone.
                remaining.pop(name, None)
            except (OSError, ValueError) as error:
                failed = True
                self.log.warning("Cannot restore backlight %s: %s", name, error)
        if remaining:
            self.store.update(**{self.KEY: {"devices": remaining}})
        else:
            self.store.remove(self.KEY)
        self.pending = failed
        if not failed:
            self._settled_inputs = inputs
        self._status.update({
            "active": bool(remaining),
            "devices": remaining,
            "pending": failed,
            "error": "restore failed" if failed else None,
        })
        return self.status()

    def restore_saved_state(self) -> bool:
        stored = self.store.load().get(self.KEY)
        if not isinstance(stored, dict):
            return False
        entries = stored.get("devices") if isinstance(stored.get("devices"), dict) else {}
        remaining = dict(entries)
        failed = False
        for name, entry in entries.items():
            brightness_path = self.sysfs_root / name / "brightness"
            if not brightness_path.is_file():
                remaining.pop(name, None)
                continue
            try:
                current = self._read_int(brightness_path)
                if current == int(entry.get("target", 0)):
                    brightness_path.write_text(
                        f"{int(entry['prior'])}\n", encoding="ascii"
                    )
                remaining.pop(name, None)
            except (OSError, ValueError, KeyError) as error:
                failed = True
                self.log.warning("Cannot restore saved backlight %s: %s", name, error)
        if remaining:
            self.store.update(**{self.KEY: {"devices": remaining}})
        else:
            self.store.remove(self.KEY)
        return not remaining and not failed

    def status(self) -> dict:
        return {**self._status, "pending": self.pending}


# ----------------------------------------------------------------------
# USB autosuspend
# ----------------------------------------------------------------------
class UsbAutosuspendController:
    KEY = "usb"

    def __init__(self, store, sysfs_root=None, logger=LOG):
        self.store = store
        self.sysfs_root = Path(
            sysfs_root or os.environ.get("TM2119_USB_SYSFS", "/sys/bus/usb/devices")
        )
        self.log = logger
        self.pending = False
        self._settled_inputs = None
        self._status = {
            "enabled": True,
            "active_devices": {},
            "matched_devices": [],
            "whitelist": [],
            "exclusions": [],
            "pending": False,
            "error": None,
        }

    def _scan(self) -> list[dict]:
        try:
            entries = sorted(self.sysfs_root.iterdir())
        except OSError:
            return []
        names = {entry.name for entry in entries if entry.is_dir()}
        devices = []
        for entry in entries:
            if not entry.is_dir():
                continue
            vendor_path = entry / "idVendor"
            product_path = entry / "idProduct"
            control_path = entry / "power" / "control"
            if not vendor_path.is_file() or not product_path.is_file():
                continue
            try:
                vendor = vendor_path.read_text(encoding="ascii").strip().lower()
                product = product_path.read_text(encoding="ascii").strip().lower()
            except OSError:
                continue
            device_id = f"{vendor}:{product}"
            is_hub = False
            class_path = entry / "bDeviceClass"
            if class_path.is_file():
                try:
                    is_hub = class_path.read_text(encoding="ascii").strip().lower() in ("09", "0x09", "9")
                except OSError:
                    pass
            if not is_hub:
                prefix = entry.name + "."
                is_hub = any(name.startswith(prefix) for name in names)
            devices.append({
                "name": entry.name,
                "id": device_id,
                "control_path": control_path,
                "is_hub": is_hub,
            })
        return devices

    @staticmethod
    def _read_control(path: Path) -> str:
        return path.read_text(encoding="ascii").strip()

    @staticmethod
    def _write_control(path: Path, value: str) -> None:
        path.write_text(f"{value}\n", encoding="ascii")

    def reconcile(
        self,
        on_battery: bool,
        enabled: bool,
        devices=(),
        exclusions=(),
    ) -> dict:
        whitelist = tuple(item.lower() for item in (devices or ()))
        excluded = {item.lower() for item in (exclusions or ())}
        inputs = (bool(on_battery), bool(enabled), whitelist, tuple(sorted(excluded)))
        self._status.update({
            "enabled": bool(enabled),
            "whitelist": list(whitelist),
            "exclusions": sorted(excluded),
        })
        if self._settled_inputs == inputs and not self.pending:
            return self.status()
        self.pending = False
        stored = self.store.load().get(self.KEY)
        section = stored if isinstance(stored, dict) else {}
        entries = section.get("devices")
        if not isinstance(entries, dict):
            entries = {}
        entries = {name: dict(entry) for name, entry in entries.items() if isinstance(entry, dict)}

        scanned = self._scan()
        by_name = {item["name"]: item for item in scanned}

        if on_battery and enabled:
            matched = []
            changed = False
            error_message = None
            for item in scanned:
                if item["id"] not in whitelist:
                    continue
                if item["id"] in excluded or item["id"] in PROTECTED_USB_IDS:
                    continue
                if item["is_hub"]:
                    continue
                matched.append(item["name"])
                control_path = item["control_path"]
                if not control_path.is_file():
                    continue
                entry = entries.get(item["name"])
                if entry is not None and entry.get("id") != item["id"]:
                    # The same sysfs port now holds a different device.
                    entries.pop(item["name"], None)
                    changed = True
                    entry = None
                try:
                    if entry is not None:
                        if self._read_control(control_path) != "auto":
                            self._write_control(control_path, "auto")
                        continue
                    original = self._read_control(control_path)
                    if original == "auto":
                        continue
                    self._write_control(control_path, "auto")
                    entries[item["name"]] = {
                        "id": item["id"],
                        "original": original,
                        "active": True,
                    }
                    changed = True
                except OSError as error:
                    self.log.warning(
                        "Cannot set USB autosuspend for %s (%s): %s",
                        item["name"], item["id"], error,
                    )
                    self.pending = True
                    error_message = f"cannot suspend {item['name']}: {error}"
            # Restore devices removed from the whitelist/exclusions while on battery.
            for name, entry in list(entries.items()):
                item = by_name.get(name)
                if item is None:
                    continue
                if item["id"] in whitelist and item["id"] not in excluded and name in matched:
                    continue
                control_path = item["control_path"]
                if control_path.is_file():
                    try:
                        if self._read_control(control_path) != entry.get("original"):
                            self._write_control(control_path, entry.get("original", "on"))
                        entries.pop(name, None)
                        changed = True
                    except OSError as error:
                        self.log.warning("Cannot restore USB device %s: %s", name, error)
                        self.pending = True
                        error_message = f"cannot restore {name}: {error}"
                else:
                    entries.pop(name, None)
                    changed = True
            if changed:
                self.store.update(**{self.KEY: {"devices": entries}})
            self._status["matched_devices"] = matched
            self._status["active_devices"] = dict(entries)
            if not self.pending:
                self._settled_inputs = inputs
                self._status["error"] = None
            else:
                self._status["error"] = error_message or "apply failed"
            return self.status()

        # Restore saved controls on AC/disable/stop.
        changed = False
        failed = False
        for name, entry in list(entries.items()):
            device_id = entry.get("id")
            item = by_name.get(name)
            if item is None or item["id"] != device_id:
                candidates = [candidate for candidate in scanned if candidate["id"] == device_id]
                item = candidates[0] if len(candidates) == 1 else None
            if item is None or not item["control_path"].is_file():
                self.log.warning("Recorded USB device %s is no longer present", name)
                entries.pop(name, None)
                changed = True
                continue
            try:
                original = entry.get("original", "on")
                if self._read_control(item["control_path"]) != original:
                    self._write_control(item["control_path"], original)
                entries.pop(name, None)
                changed = True
            except OSError as error:
                failed = True
                self.log.warning("Cannot restore USB device %s: %s", name, error)
        if entries:
            self.store.update(**{self.KEY: {"devices": entries}})
        else:
            self.store.remove(self.KEY)
        self.pending = failed
        if not failed:
            self._settled_inputs = inputs
        self._status.update({
            "active_devices": dict(entries),
            "matched_devices": [],
            "pending": failed,
            "error": "restore failed" if failed else None,
        })
        return self.status()

    def restore_saved_state(self) -> bool:
        stored = self.store.load().get(self.KEY)
        if not isinstance(stored, dict):
            return False
        entries = stored.get("devices") if isinstance(stored.get("devices"), dict) else {}
        scanned = self._scan()
        by_name = {item["name"]: item for item in scanned}
        failed = False
        for name, entry in list(entries.items()):
            device_id = entry.get("id")
            item = by_name.get(name)
            if item is None or item["id"] != device_id:
                candidates = [candidate for candidate in scanned if candidate["id"] == device_id]
                item = candidates[0] if len(candidates) == 1 else None
            if item is None or not item["control_path"].is_file():
                self.log.warning("Recorded USB device %s is no longer present", name)
                entries.pop(name, None)
                continue
            try:
                original = entry.get("original", "on")
                if self._read_control(item["control_path"]) != original:
                    self._write_control(item["control_path"], original)
            except OSError as error:
                failed = True
                self.log.warning("Cannot restore saved USB device %s: %s", name, error)
                continue
            entries.pop(name, None)
        if entries:
            self.store.update(**{self.KEY: {"devices": entries}})
        else:
            self.store.remove(self.KEY)
        return not entries and not failed

    def status(self) -> dict:
        return {**self._status, "pending": self.pending}


# ----------------------------------------------------------------------
# Xray failover timer drop-in
# ----------------------------------------------------------------------
class XrayTimerController:
    KEY = "xray"

    def __init__(self, runner, store, dropin_dir=None, logger=LOG):
        self.runner = runner
        self.store = store
        self.dropin_dir = Path(
            dropin_dir
            or os.environ.get(
                "TM2119_XRAY_DROPIN_DIR",
                "/etc/systemd/system/xray-failover.timer.d",
            )
        )
        self.dropin_path = self.dropin_dir / XRAY_DROPIN_NAME
        self.log = logger
        self.pending = False
        self._pending_reload = False
        self._settled_inputs = None
        self._status = {
            "enabled": True,
            "interval_seconds": 30,
            "active": False,
            "timer_present": None,
            "dropin": str(self.dropin_path),
            "pending": False,
            "error": None,
        }

    def _run(self, args: list[str]):
        try:
            return self.runner.run(args)
        except FileNotFoundError as error:
            raise SideEffectError(f"systemctl not available: {error}") from error
        except (OSError, subprocess.SubprocessError) as error:
            raise SideEffectError(str(error)) from error

    def timer_state(self) -> str:
        """Return 'present', 'missing' for unit-not-found, or 'error'."""
        try:
            result = self._run(["cat", XRAY_UNIT])
        except SideEffectError:
            return "error"
        if getattr(result, "returncode", 1) == 0:
            return "present"
        detail = " ".join(
            part for part in (
                (getattr(result, "stdout", "") or "").strip().lower(),
                (getattr(result, "stderr", "") or "").strip().lower(),
            ) if part
        )
        if (
            "no files found" in detail
            or "could not be found" in detail
            or "not found" in detail
            or (
                "unit" in detail
                and (
                    "no such file" in detail
                    or "does not exist" in detail
                )
            )
        ):
            return "missing"
        return "error"

    def timer_exists(self) -> bool:
        return self.timer_state() == "present"

    @staticmethod
    def render_dropin(interval: int) -> str:
        return (
            "# Managed by tm2119-power-profile; restored on AC/disable/uninstall.\n"
            "[Timer]\n"
            "OnUnitActiveSec=\n"
            f"OnUnitActiveSec={int(interval)}s\n"
        )

    def _write_dropin(self, content: str) -> None:
        self.dropin_dir.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".xray-timer.", dir=self.dropin_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o644)
            os.replace(temporary, self.dropin_path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def _run_checked(self, command: list[str]) -> None:
        result = self._run(command)
        if getattr(result, "returncode", 1) != 0:
            stderr = (getattr(result, "stderr", "") or "").strip()
            raise SideEffectError(
                f"systemctl {' '.join(command)} failed: {stderr or result.returncode}"
            )

    def _daemon_reload(self) -> None:
        self._run_checked(["daemon-reload"])

    def _reload_and_restart(self) -> None:
        self._daemon_reload()
        self._run_checked(["try-restart", XRAY_UNIT])

    def _mark_reload_pending(self, state: dict, interval: int) -> None:
        self._pending_reload = True
        updated = dict(state)
        updated["reload_pending"] = True
        updated.setdefault("interval", int(interval))
        updated.setdefault("dropin", str(self.dropin_path))
        try:
            self.store.update(**{self.KEY: updated})
        except OSError:
            pass

    def reconcile(self, on_battery: bool, enabled: bool, interval: int) -> dict:
        inputs = (bool(on_battery), bool(enabled), int(interval))
        self._status.update({
            "enabled": bool(enabled),
            "interval_seconds": int(interval),
        })
        desired_active = bool(on_battery and enabled)
        stored = self.store.load().get(self.KEY)
        state = stored if isinstance(stored, dict) else {}
        was_active = bool(state.get("active"))

        timer_status = self.timer_state()
        if timer_status == "error":
            self.pending = True
            self._settled_inputs = None
            self.log.warning(
                "Could not check xray-failover.timer; will retry"
            )
            self._status.update({
                "timer_present": None,
                "pending": True,
                "error": "could not check xray-failover.timer",
            })
            return self.status()
        if timer_status == "missing":
            self._status["timer_present"] = False
            try:
                changed = False
                if self.dropin_path.exists():
                    self.dropin_path.unlink()
                    changed = True
                if changed or state.get("reload_pending") or self._pending_reload:
                    self._mark_reload_pending(state, interval)
                    self._daemon_reload()
            except (OSError, SideEffectError) as error:
                self.pending = True
                self._settled_inputs = None
                self.log.warning(
                    "Could not clean stale xray timer drop-in: %s; will retry",
                    error,
                )
                self._status.update({
                    "pending": True,
                    "error": f"could not clean xray timer drop-in: {error}",
                })
                return self.status()
            self.log.info("xray-failover.timer not present; skipping timer management")
            self._pending_reload = False
            self.store.update(**{
                self.KEY: {
                    "active": False,
                    "interval": int(interval),
                    "dropin": str(self.dropin_path),
                }
            })
            self._settled_inputs = inputs
            self.pending = False
            self._status.update({"active": False, "pending": False, "error": None})
            return self.status()

        self._status["timer_present"] = True
        if self._settled_inputs == inputs and not self.pending:
            if desired_active:
                try:
                    cached = (
                        was_active
                        and not state.get("reload_pending")
                        and not self._pending_reload
                        and self.dropin_path.is_file()
                        and self.dropin_path.read_text(encoding="utf-8")
                        == self.render_dropin(interval)
                    )
                except OSError:
                    cached = False
                if cached:
                    return self.status()
            elif (
                not was_active
                and not state.get("reload_pending")
                and not self._pending_reload
                and not self.dropin_path.exists()
            ):
                return self.status()

        try:
            if desired_active:
                desired_content = self.render_dropin(interval)
                current = (
                    self.dropin_path.read_text(encoding="utf-8")
                    if self.dropin_path.is_file()
                    else None
                )
                changed = current != desired_content
                if changed:
                    self._write_dropin(desired_content)
                needs_reload = (
                    changed
                    or not was_active
                    or state.get("interval") != int(interval)
                    or bool(state.get("reload_pending"))
                    or self._pending_reload
                )
                if needs_reload:
                    self._mark_reload_pending(state, interval)
                    self._reload_and_restart()
                self._pending_reload = False
                self.store.update(**{
                    self.KEY: {
                        "active": True,
                        "interval": int(interval),
                        "dropin": str(self.dropin_path),
                    }
                })
                self._status.update({
                    "active": True,
                    "pending": False,
                    "error": None,
                })
            else:
                changed = False
                if self.dropin_path.exists():
                    self.dropin_path.unlink()
                    changed = True
                needs_reload = (
                    changed
                    or was_active
                    or bool(state.get("reload_pending"))
                    or self._pending_reload
                )
                if needs_reload:
                    self._mark_reload_pending(state, interval)
                    self._reload_and_restart()
                self._pending_reload = False
                self.store.update(**{
                    self.KEY: {
                        "active": False,
                        "interval": int(interval),
                        "dropin": str(self.dropin_path),
                    }
                })
                self._status.update({
                    "active": False,
                    "pending": False,
                    "error": None,
                })
            self.pending = False
            self._settled_inputs = inputs
        except (OSError, SideEffectError) as error:
            self.pending = True
            self._settled_inputs = None
            self.log.warning("Xray timer management failed: %s; will retry", error)
            self._status.update({"pending": True, "error": str(error)})
        return self.status()

    def restore_saved_state(self) -> bool:
        stored = self.store.load().get(self.KEY)
        state = stored if isinstance(stored, dict) else {}
        try:
            needs_cleanup = (
                self.dropin_path.exists()
                or bool(state.get("active"))
                or bool(state.get("reload_pending"))
                or self._pending_reload
            )
            timer_status = None
            if needs_cleanup:
                timer_status = self.timer_state()
                if timer_status == "error":
                    raise SideEffectError("could not check xray-failover.timer")
            if self.dropin_path.exists():
                self.dropin_path.unlink()
                self._pending_reload = True
            if needs_cleanup and timer_status == "present":
                self._pending_reload = True
                self._reload_and_restart()
            if self.dropin_dir.is_dir() and not any(self.dropin_dir.iterdir()):
                self.dropin_dir.rmdir()
        except (OSError, SideEffectError) as error:
            if self._pending_reload:
                self._mark_reload_pending(state, state.get("interval", 30))
            self.log.warning("Could not restore xray timer drop-in: %s", error)
            return False
        self._pending_reload = False
        self.store.remove(self.KEY)
        return True

    def status(self) -> dict:
        return {**self._status, "pending": self.pending}


# ----------------------------------------------------------------------
# PPD amdgpu_dpm action
# ----------------------------------------------------------------------
class PpdActionController:
    ACTION = "amdgpu_dpm"

    def __init__(
        self,
        ppd,
        conflict_store,
        runner=None,
        logger=LOG,
        dpm_paths=(),
    ):
        self.ppd = ppd
        self.conflict_store = conflict_store
        self.runner = runner
        self.log = logger
        self.dpm_paths = tuple(dpm_paths)
        self._status = {
            "supported": None,
            "toggle_enabled": True,
            "automatic_policy": True,
            "desired": None,
            "current_enabled": None,
            "prior_enabled": None,
            "changed": False,
            "error": None,
        }
        self.pending = False

    def _refresh_ppd(self) -> None:
        refresh = getattr(self.ppd, "refresh", None)
        if callable(refresh):
            refresh()

    def _fallback_configure(self, enabled: bool) -> None:
        if self.runner is None:
            raise SideEffectError("no powerprofilesctl fallback runner")
        option = "--enable" if enabled else "--disable"
        result = self.runner.run(["configure-action", self.ACTION, option])
        if getattr(result, "returncode", 1) != 0:
            stderr = (getattr(result, "stderr", "") or "").strip()
            raise SideEffectError(stderr or "powerprofilesctl configure-action failed")

    def reconcile(self, automatic_enabled: bool, toggle_enabled: bool) -> dict:
        self._status.update({
            "automatic_policy": bool(automatic_enabled),
            "toggle_enabled": bool(toggle_enabled),
        })
        try:
            self._refresh_ppd()
            current = self.ppd.action_enabled(self.ACTION)
        except Exception as error:  # noqa: BLE001 - side-effect failures isolated
            self.log.warning("Could not read PPD %s action state: %s", self.ACTION, error)
            self._status["error"] = str(error)
            self.pending = True
            return self.status()
        if current is None:
            self._status.update({
                "supported": False,
                "error": None,
                "changed": False,
            })
            self.pending = False
            return self.status()

        conflict = self.conflict_store.load()
        prior_entry = conflict.get(self.ACTION)
        if not isinstance(prior_entry, dict) or "enabled" not in prior_entry:
            prior = bool(current)
            conflict[self.ACTION] = {
                "supported": True,
                "enabled": prior,
            }
            try:
                self.conflict_store.save(conflict)
            except Exception as error:  # noqa: BLE001 - side-effect failures isolated
                message = (
                    f"could not record PPD {self.ACTION} prior state: {error}"
                )
                self.log.warning("%s; will retry", message)
                self.pending = True
                self._status.update({
                    "supported": True,
                    "desired": None,
                    "current_enabled": current,
                    "prior_enabled": None,
                    "changed": False,
                    "error": message,
                })
                return self.status()
        else:
            prior = bool(prior_entry["enabled"])
        desired = bool(automatic_enabled and toggle_enabled)
        if not (automatic_enabled and toggle_enabled):
            desired = prior
        changed = False
        error = None
        if current != desired:
            try:
                self.ppd.set_action_enabled(self.ACTION, desired)
                changed = True
                current = desired
            except Exception as primary_error:  # noqa: BLE001
                try:
                    self._fallback_configure(desired)
                    changed = True
                    current = desired
                except Exception as fallback_error:  # noqa: BLE001
                    error = f"{primary_error}; fallback: {fallback_error}"
                    self.log.warning(
                        "Could not set PPD %s=%s: %s",
                        self.ACTION, desired, error,
                    )
        self.pending = error is not None
        if changed and desired is False:
            # PPD stops calling an opt-in action once disabled but does not
            # restore its sysfs value; release a forced "low" GPU DPM level.
            restore_forced_low_gpu_dpm(self.dpm_paths, self.log)
        self._status.update({
            "supported": True,
            "desired": desired,
            "current_enabled": current,
            "prior_enabled": prior,
            "changed": changed,
            "error": error,
        })
        return self.status()

    def status(self) -> dict:
        return {**self._status, "pending": self.pending}


class SideEffectCoordinator:
    def __init__(
        self,
        *,
        refresh: RefreshController,
        brightness: BrightnessController,
        usb: UsbAutosuspendController,
        xray: XrayTimerController,
        ppd_action: PpdActionController,
        logger=LOG,
    ):
        self.refresh = refresh
        self.brightness = brightness
        self.usb = usb
        self.xray = xray
        self.ppd_action = ppd_action
        self.log = logger

    def reconcile(self, on_battery: bool, config) -> dict:
        automatic = bool(config.automatic_policy)
        actions = [
            ("refresh", lambda: self.refresh.reconcile(
                on_battery, automatic and config.refresh_60hz_battery
            )),
            ("brightness", lambda: self.brightness.reconcile(
                on_battery,
                automatic and config.brightness_cap_enabled,
                config.brightness_cap_percent,
            )),
            ("usb", lambda: self.usb.reconcile(
                on_battery,
                automatic and config.usb_autosuspend_enabled,
                config.usb_autosuspend_devices,
                config.usb_autosuspend_exclusions,
            )),
            ("xray", lambda: self.xray.reconcile(
                on_battery,
                automatic and config.xray_timer_enabled,
                config.xray_timer_battery_interval,
            )),
            ("amdgpu_dpm", lambda: self.ppd_action.reconcile(
                automatic, config.amdgpu_dpm_enabled
            )),
        ]
        for name, action in actions:
            try:
                action()
            except Exception as error:  # noqa: BLE001 - failure isolation
                self.log.warning("Side effect %s failed: %s", name, error)
        return self.status()

    def restore_all(self) -> dict:
        actions = [
            ("refresh", lambda: self.refresh.reconcile(False, True)),
            ("brightness", lambda: self.brightness.reconcile(False, False, 80)),
            ("usb", lambda: self.usb.reconcile(False, False, (), ())),
            ("xray", lambda: self.xray.reconcile(False, False, 30)),
            ("amdgpu_dpm", lambda: self.ppd_action.reconcile(False, False)),
        ]
        for name, action in actions:
            try:
                action()
            except Exception as error:  # noqa: BLE001
                self.log.warning("Side effect restore %s failed: %s", name, error)
        return self.status()

    def status(self) -> dict:
        return {
            "refresh": self.refresh.status(),
            "brightness": self.brightness.status(),
            "usb": self.usb.status(),
            "xray": self.xray.status(),
            "amdgpu_dpm": self.ppd_action.status(),
        }
