"""Shared gdctl display-layout parsing and complete non-persistent writes."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
import subprocess

from .desktop import desktop_sessions, run_as_desktop

MODE_TOKEN_RE = re.compile(r"\b(\d+x\d+@[0-9.]+)\b")
_MONITOR_HEADER_RE = re.compile(r"Monitor\s+(\S+)")
_LOGICAL_HEADER_RE = re.compile(r"Logical monitor\s+#?(\d*)", re.IGNORECASE)
_POSITION_RE = re.compile(r"Position:\s*\((-?\d+),\s*(-?\d+)\)")
_SCALE_RE = re.compile(r"Scale:\s*([0-9.]+)")
_TRANSFORM_RE = re.compile(r"Transform:\s*(\S+)")
_PRIMARY_RE = re.compile(r"Primary:\s*(yes|no)", re.IGNORECASE)
_DISPLAY_NAME_RE = re.compile(r"\(([^()]*)\)\s*$")
_PROPERTY_ARROW_RE = re.compile(r"⇒|→|=>|->")
_COLOR_MODE_RE = re.compile(r"\bcolor-mode\b\s*(?:⇒|→|=>|->)\s*(\S+)")
_RGB_RANGE_RE = re.compile(r"\brgb-range\b\s*(?:⇒|→|=>|->)\s*(\S+)")


class SideEffectError(RuntimeError):
    pass


class DesktopUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ConnectorInfo:
    name: str
    builtin: bool = False
    display_name: str = ""
    vendor: str = ""
    product: str = ""
    current_mode: str | None = None
    modes: tuple[str, ...] = ()
    color_mode: str | None = None
    rgb_range: str | None = None


@dataclass(frozen=True)
class LogicalMonitorInfo:
    index: int
    x: int = 0
    y: int = 0
    scale: str | None = None
    transform: str = "normal"
    primary: bool = False
    connectors: tuple[str, ...] = ()


@dataclass(frozen=True)
class DisplayLayout:
    connectors: tuple[ConnectorInfo, ...] = ()
    logical_monitors: tuple[LogicalMonitorInfo, ...] = ()

    def connector(self, name: str) -> ConnectorInfo | None:
        for connector in self.connectors:
            if connector.name == name:
                return connector
        return None

    @property
    def builtin_connector(self) -> ConnectorInfo | None:
        for connector in self.connectors:
            if connector.builtin:
                return connector
        return None

    @property
    def builtin_logical(self) -> LogicalMonitorInfo | None:
        builtin = self.builtin_connector
        if builtin is None:
            return None
        for logical in self.logical_monitors:
            if builtin.name in logical.connectors:
                return logical
        return None

    @property
    def current_mode(self) -> str | None:
        builtin = self.builtin_connector
        return builtin.current_mode if builtin is not None else None

    @property
    def modes(self) -> tuple[str, ...]:
        builtin = self.builtin_connector
        return builtin.modes if builtin is not None else ()

    @property
    def is_single_builtin(self) -> bool:
        builtin = self.builtin_connector
        if builtin is None or len(self.connectors) != 1:
            return False
        if len(self.logical_monitors) != 1:
            return False
        return tuple(self.logical_monitors[0].connectors) == (builtin.name,)


def _split_sections(output: str) -> tuple[list[str], list[str]]:
    monitor_lines: list[str] = []
    logical_lines: list[str] = []
    section = None
    for line in (output or "").splitlines():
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
    return monitor_lines, logical_lines


def _is_builtin(connector: str, display_name: str) -> bool:
    if "built-in display" in (display_name or "").lower():
        return True
    lowered = connector.lower()
    return lowered.startswith(("edp", "lvds", "dsi"))


def _parse_monitor_blocks(lines: list[str]) -> list[ConnectorInfo]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("├──", "└──", "│", " ")) or "Monitor " in line:
            match = _MONITOR_HEADER_RE.search(line)
            if match and not stripped.startswith(("Vendor:", "Product:", "Serial:")):
                header = stripped
                # Ignore any monitor-like text inside mode/property blocks.
                if "Monitor " in header and not header.startswith(("Modes", "Current")):
                    current = [line]
                    blocks.append(current)
                    continue
        if current is not None:
            current.append(line)
    connectors: list[ConnectorInfo] = []
    for block in blocks:
        header = block[0]
        match = _MONITOR_HEADER_RE.search(header)
        if not match:
            continue
        name = match.group(1)
        display_match = _DISPLAY_NAME_RE.search(header.strip())
        display_name = display_match.group(1) if display_match else ""
        vendor = ""
        product = ""
        current_mode = None
        modes: list[str] = []
        color_mode = None
        rgb_range = None
        for index, line in enumerate(block):
            stripped = line.strip()
            if stripped.startswith("Vendor:"):
                vendor = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("Product:"):
                product = stripped.split(":", 1)[1].strip()
            color_match = _COLOR_MODE_RE.search(stripped)
            if color_match:
                color_mode = color_match.group(1)
            rgb_match = _RGB_RANGE_RE.search(stripped)
            if rgb_match:
                rgb_range = rgb_match.group(1)
            if (
                "mode" in stripped.lower()
                and "modes (" not in stripped.lower()
                and not _PROPERTY_ARROW_RE.search(stripped)
            ):
                tail = stripped
                if "Current mode" in stripped or "Preferred mode" in stripped:
                    tail = stripped.split("mode", 1)[1]
                token = MODE_TOKEN_RE.search(tail)
                if not token:
                    for following in block[index + 1:index + 4]:
                        token = MODE_TOKEN_RE.search(following)
                        if token:
                            break
                if token and current_mode is None:
                    current_mode = token.group(1)
            for token in MODE_TOKEN_RE.finditer(stripped):
                if token.group(1) not in modes:
                    modes.append(token.group(1))
        connectors.append(ConnectorInfo(
            name=name,
            builtin=_is_builtin(name, display_name),
            display_name=display_name,
            vendor=vendor,
            product=product,
            current_mode=current_mode,
            modes=tuple(modes),
            color_mode=color_mode,
            rgb_range=rgb_range,
        ))
    return connectors


def _logical_blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in lines:
        stripped = line.strip()
        if _LOGICAL_HEADER_RE.search(stripped):
            current = [line]
            blocks.append(current)
        elif current is not None:
            current.append(line)
    if not blocks and any(line.strip() for line in lines):
        blocks.append(list(lines))
    return blocks


def parse_display_layout(output: str) -> DisplayLayout:
    monitor_lines, logical_lines = _split_sections(output)
    connectors = _parse_monitor_blocks(monitor_lines)
    blocks = _logical_blocks(logical_lines)
    names = [connector.name for connector in connectors]
    logicals: list[LogicalMonitorInfo] = []
    for index, block in enumerate(blocks, 1):
        text = "\n".join(block)
        header_match = _LOGICAL_HEADER_RE.search(text)
        header_index = index
        if header_match and header_match.group(1):
            header_index = int(header_match.group(1))
        position = _POSITION_RE.search(text)
        x = int(position.group(1)) if position else 0
        y = int(position.group(2)) if position else 0
        scale_match = _SCALE_RE.search(text)
        scale = scale_match.group(1) if scale_match else None
        transform_match = _TRANSFORM_RE.search(text)
        transform = transform_match.group(1) if transform_match else "normal"
        primary_match = _PRIMARY_RE.search(text)
        primary = bool(primary_match and primary_match.group(1).lower() == "yes")
        members: list[str] = []
        for name in names:
            pattern = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
            if re.search(pattern, text):
                members.append(name)
        if not members:
            if len(blocks) == len(connectors):
                members = [connectors[index - 1].name]
            elif len(blocks) == 1 and len(connectors) == 1:
                members = [connectors[0].name]
            elif len(blocks) == 1:
                members = list(names)
        logicals.append(LogicalMonitorInfo(
            index=header_index,
            x=x,
            y=y,
            scale=scale,
            transform=transform,
            primary=primary,
            connectors=tuple(members),
        ))
    # Assign any unassigned connector when a single logical monitor has no members.
    if len(logicals) == 1 and not logicals[0].connectors and connectors:
        logicals[0] = replace(logicals[0], connectors=tuple(names))
    return DisplayLayout(tuple(connectors), tuple(logicals))


def combine_display_layouts(show_layout: DisplayLayout, modes_layout: DisplayLayout) -> DisplayLayout:
    """Merge `gdctl show` layout with modes from `gdctl show --modes`."""
    connectors: list[ConnectorInfo] = list(show_layout.connectors)
    by_name = {connector.name: index for index, connector in enumerate(connectors)}
    for extra in modes_layout.connectors:
        if extra.name in by_name:
            index = by_name[extra.name]
            existing = connectors[index]
            modes = list(existing.modes)
            for mode in extra.modes:
                if mode not in modes:
                    modes.append(mode)
            connectors[index] = replace(
                existing,
                current_mode=existing.current_mode or extra.current_mode,
                modes=tuple(modes),
            )
        else:
            by_name[extra.name] = len(connectors)
            connectors.append(extra)
    logical = show_layout.logical_monitors or modes_layout.logical_monitors
    return DisplayLayout(tuple(connectors), tuple(logical))


def parse_gdctl_show(output: str) -> dict:
    """Legacy dict view of a gdctl show output (kept for CLI/test helpers)."""
    layout = parse_display_layout(output)
    builtin = layout.builtin_connector
    logical = layout.builtin_logical
    return {
        "connector": builtin.name if builtin is not None else None,
        "current_mode": builtin.current_mode if builtin is not None else None,
        "modes": list(builtin.modes) if builtin is not None else [],
        "color_mode": builtin.color_mode if builtin is not None else None,
        "rgb_range": builtin.rgb_range if builtin is not None else None,
        "layout": {
            "scale": logical.scale if logical is not None else None,
            "transform": logical.transform if logical is not None else "normal",
            "x": logical.x if logical is not None else 0,
            "y": logical.y if logical is not None else 0,
            "primary": logical.primary if logical is not None else False,
            "color_mode": builtin.color_mode if builtin is not None else None,
            "rgb_range": builtin.rgb_range if builtin is not None else None,
        },
        "display": layout,
    }


def build_gdctl_set_args(connector: str, mode: str, layout: dict | None) -> list[str]:
    """Legacy single-monitor arg builder (kept for compatibility/tests)."""
    args = [
        "set", "--logical-monitor",
        "--monitor", connector,
        "--mode", mode,
    ]
    layout = layout or {}
    if layout.get("color_mode"):
        args.extend(["--color-mode", str(layout["color_mode"])])
    if layout.get("rgb_range"):
        args.extend(["--rgb-range", str(layout["rgb_range"])])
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


def build_gdctl_layout_args(
    layout: DisplayLayout,
    changes: dict[str, dict[str, str]] | None = None,
) -> list[str]:
    """Build a complete `gdctl set --logical-monitor ...` command.

    Every logical monitor and its connectors are emitted so other monitors are
    preserved; `gdctl set` stays non-persistent. `changes` maps connector name
    to overrides owned by the caller (for example `{"mode": "..."}` or
    `{"scale": "1"}`); fields not owned by the caller come from `layout`.
    Each monitor's `color_mode`/`rgb_range` is re-emitted after `--mode` so HDR
    and RGB range are preserved across non-persistent writes.
    """
    changes = changes or {}
    logicals = list(layout.logical_monitors)
    if not logicals:
        builtin = layout.builtin_connector
        if builtin is None:
            raise SideEffectError("display layout has no logical monitors")
        logicals = [LogicalMonitorInfo(
            index=1,
            x=0,
            y=0,
            scale=None,
            transform="normal",
            primary=False,
            connectors=(builtin.name,),
        )]
    args = ["set"]
    covered: set[str] = set()
    for logical in logicals:
        connectors = list(logical.connectors)
        if not connectors:
            raise SideEffectError("logical monitor has no connectors")
        args.append("--logical-monitor")
        for name in connectors:
            connector = layout.connector(name)
            override = changes.get(name, {})
            mode = override.get("mode")
            if mode is None and connector is not None:
                mode = connector.current_mode
            color_mode = override.get("color_mode")
            if color_mode is None and connector is not None:
                color_mode = connector.color_mode
            rgb_range = override.get("rgb_range")
            if rgb_range is None and connector is not None:
                rgb_range = connector.rgb_range
            args.extend(["--monitor", name])
            if mode:
                args.extend(["--mode", str(mode)])
            if color_mode:
                args.extend(["--color-mode", str(color_mode)])
            if rgb_range:
                args.extend(["--rgb-range", str(rgb_range)])
            covered.add(name)
        scale = logical.scale
        for name in connectors:
            override = changes.get(name, {})
            if "scale" in override and override["scale"] is not None:
                scale = override["scale"]
        if scale is not None:
            args.extend(["--scale", str(scale)])
        if logical.transform:
            args.extend(["--transform", str(logical.transform)])
        args.extend(["--x", str(logical.x), "--y", str(logical.y)])
        if logical.primary:
            args.append("--primary")
    for name in changes:
        if name not in covered:
            raise SideEffectError(
                f"cannot update connector {name}: not present in any logical monitor"
            )
    return args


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
