"""Focused-window fullscreen sensor: extension primary, X11/EWMH fallback."""

from __future__ import annotations

from dataclasses import dataclass, replace
import logging
import os
from pathlib import Path
import re
import subprocess
import time

from .desktop import DesktopSession, desktop_sessions, run_as_desktop

LOG = logging.getLogger("tm2119-power")

EXTENSION_DEST = "org.gnome.Shell"
EXTENSION_OBJECT_PATH = "/org/tm2119/PowerProfile"
EXTENSION_INTERFACE = "org.tm2119.PowerProfile"
EXTENSION_METHOD = "GetFocusedWindowState"
DEFAULT_TIMEOUT = 0.8
DEFAULT_COMMAND_TIMEOUT = 0.35
EXTENSION_BUDGET_FRACTION = 0.5
EXTENSION_BUDGET_CAP = 0.4

_EXT_REPLY_RE = re.compile(
    r"^\(\s*(true|false)\s*,\s*(?:uint32\s+)?(\d+)\s*,\s*(['\"])(.*?)\3\s*\)$",
    re.DOTALL,
)
_ACTIVE_WINDOW_RE = re.compile(
    r"_NET_ACTIVE_WINDOW[^\n]*?window id #\s*(0x[0-9a-fA-F]+|\d+)"
)
_WMCTRL_LINE_RE = re.compile(
    r"^\s*(0x[0-9a-fA-F]+)\s+(-?\d+)\s+(\d+)\s+"
    r"(-?\d+)\s+(-?\d+)\s+(\d+)\s+(\d+)\s+(.*)$"
)
_FULLSCREEN_RE = re.compile(r"(?<![A-Z_])_NET_WM_STATE_FULLSCREEN(?![A-Z_])")
_WM_PID_RE = re.compile(r"_NET_WM_PID\(CARDINAL\)\s*=\s*(\d+)")
_USER_SLICE_UID_RE = re.compile(r"user-(\d+)\.slice")


class SensorUnavailable(RuntimeError):
    """Raised when a fullscreen sensor source cannot answer."""


@dataclass(frozen=True)
class FocusedWindowState:
    fullscreen: bool
    pid: int
    wm_class: str
    source: str = ""


def _unescape_gvariant_string(value: str) -> str:
    return value.replace("\\'", "'").replace("\\\\", "\\")


def parse_extension_reply(text: str) -> FocusedWindowState:
    """Parse `gdbus call ... GetFocusedWindowState` output."""
    if not isinstance(text, str):
        raise SensorUnavailable("extension reply is not text")
    match = _EXT_REPLY_RE.match(text.strip())
    if not match:
        raise SensorUnavailable(f"malformed GetFocusedWindowState reply: {text.strip()!r}")
    fullscreen = match.group(1) == "true"
    pid = int(match.group(2))
    wm_class = _unescape_gvariant_string(match.group(4))
    return FocusedWindowState(fullscreen, max(0, pid), wm_class, "extension")


def parse_active_window_id(text: str) -> int | None:
    """Return the active X11 window id from `xprop -root _NET_ACTIVE_WINDOW`."""
    if not text:
        raise SensorUnavailable("empty _NET_ACTIVE_WINDOW output")
    match = _ACTIVE_WINDOW_RE.search(text)
    if not match:
        if re.search(r"_NET_ACTIVE_WINDOW[^\n]*:\s*not found", text, re.I):
            return None
        raise SensorUnavailable(
            f"could not parse _NET_ACTIVE_WINDOW: {text.strip()!r}"
        )
    value = int(match.group(1), 0)
    return value or None


def parse_wmctrl_windows(text: str) -> dict[int, tuple[int, str]]:
    """Parse `wmctrl -lpGx` into {window_id: (pid, wm_class)}."""
    windows: dict[int, tuple[int, str]] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _WMCTRL_LINE_RE.match(line)
        if not match:
            continue
        try:
            window_id = int(match.group(1), 16)
            pid = int(match.group(3))
        except ValueError:
            continue
        tail = match.group(8).strip()
        parts = tail.split()
        if len(parts) >= 3:
            wm_class = parts[0]
            # parts[1] is the client hostname; the remainder is the title.
        elif len(parts) == 2:
            # Empty WM_CLASS field: hostname plus title.
            wm_class = ""
        elif len(parts) == 1:
            wm_class = parts[0] if "." in parts[0] else ""
        else:
            wm_class = ""
        windows[window_id] = (max(0, pid), wm_class)
    return windows


def parse_fullscreen_properties(text: str) -> tuple[bool, int | None]:
    """Parse `_NET_WM_STATE` fullscreen flag and `_NET_WM_PID` from xprop."""
    fullscreen = bool(_FULLSCREEN_RE.search(text or ""))
    match = _WM_PID_RE.search(text or "")
    pid = int(match.group(1)) if match else None
    return fullscreen, pid


def _proc_display_for_uid(proc_root, uid: int) -> str | None:
    candidates: list[tuple[int, int, str]] = []
    proc_path = Path(proc_root)
    try:
        entries = list(proc_path.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        if stat.st_uid != uid:
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            comm = ""
        try:
            environ = (entry / "environ").read_bytes()
        except OSError:
            continue
        display = None
        for item in environ.split(b"\0"):
            if item.startswith(b"DISPLAY="):
                display = item[len(b"DISPLAY="):].decode("utf-8", "replace").strip()
                break
        if not display:
            continue
        priority = 0 if comm in ("gnome-shell", "Xwayland") else 1
        candidates.append((priority, int(entry.name), display))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def discover_x11_environment(
    session: DesktopSession | None,
    *,
    proc_root="/proc",
    runtime_dir=None,
    xauth_glob=".mutter-Xwaylandauth.*",
) -> tuple[str | None, str | None]:
    """Discover DISPLAY + Xauthority for the desktop user, never root env."""
    if session is None or session.uid == 0:
        return None, None
    uid = int(session.uid)
    display = _proc_display_for_uid(proc_root, uid)
    if display is None:
        # If no user process exposes DISPLAY, fall back to a user-owned
        # Xauthority filename hint only for the conventional :0 display.
        # Never read root's DISPLAY/XAUTHORITY environment.
        display = None
    runtime = Path(runtime_dir or session.runtime_dir or f"/run/user/{uid}")
    xauth = None
    try:
        matches = sorted(runtime.glob(xauth_glob))
    except OSError:
        matches = []
    for candidate in matches:
        try:
            if candidate.is_file() and candidate.stat().st_uid == uid:
                xauth = str(candidate)
                break
        except OSError:
            continue
    return display, xauth


class ExtensionSensor:
    """Read focused-window facts from the installed OSD extension."""

    def __init__(self, *, runner=None, uid=None, timeout=DEFAULT_TIMEOUT):
        self.runner = runner
        self.uid = uid
        self.timeout = float(timeout)

    def _default_runner(self, command, timeout, _env):
        sessions = desktop_sessions(self.uid)
        if not sessions:
            raise SensorUnavailable("no desktop session available")
        return run_as_desktop(command, session=sessions[0], timeout=timeout)

    def read(self, timeout: float | None = None) -> FocusedWindowState:
        budget = self.timeout if timeout is None else float(timeout)
        command = [
            "gdbus", "call", "--session",
            "--dest", EXTENSION_DEST,
            "--object-path", EXTENSION_OBJECT_PATH,
            "--method", f"{EXTENSION_INTERFACE}.{EXTENSION_METHOD}",
        ]
        runner = self.runner or self._default_runner
        try:
            result = runner(command, budget, None)
        except SensorUnavailable:
            raise
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            raise SensorUnavailable(f"extension sensor unavailable: {error}") from error
        if getattr(result, "returncode", 1) != 0:
            detail = (
                (getattr(result, "stderr", "") or "").strip()
                or (getattr(result, "stdout", "") or "").strip()
                or f"gdbus exited with {result.returncode}"
            )
            raise SensorUnavailable(f"extension sensor failed: {detail}")
        return parse_extension_reply(getattr(result, "stdout", "") or "")


class X11EwmhSensor:
    """Fallback sensor using wmctrl/xprop under the desktop user's X env."""

    def __init__(
        self,
        *,
        runner=None,
        session: DesktopSession | None = None,
        uid=None,
        env_provider=None,
        proc_root="/proc",
        runtime_dir=None,
        xauth_glob=".mutter-Xwaylandauth.*",
        timeout=DEFAULT_TIMEOUT,
        command_timeout=DEFAULT_COMMAND_TIMEOUT,
    ):
        self.runner = runner
        self.session = session
        self.uid = uid
        self.env_provider = env_provider
        self.proc_root = proc_root
        self.runtime_dir = runtime_dir
        self.xauth_glob = xauth_glob
        self.timeout = float(timeout)
        self.command_timeout = float(command_timeout)

    def _resolve_session(self) -> DesktopSession:
        if self.session is not None:
            return self.session
        sessions = desktop_sessions(self.uid)
        if not sessions:
            raise SensorUnavailable("no desktop session available for X11 fallback")
        return sessions[0]

    def _environment(self, session: DesktopSession) -> dict:
        if self.env_provider is not None:
            display, xauth = self.env_provider(session)
        else:
            display, xauth = discover_x11_environment(
                session,
                proc_root=self.proc_root,
                runtime_dir=self.runtime_dir,
                xauth_glob=self.xauth_glob,
            )
        if not display:
            raise SensorUnavailable("no X11 DISPLAY discovered for desktop user")
        env = {
            "DISPLAY": display,
            "PATH": "/usr/local/bin:/usr/bin:/bin",
        }
        if xauth:
            env["XAUTHORITY"] = xauth
        return env

    def _run(self, command, timeout, session, env):
        if self.runner is not None:
            return self.runner(command, timeout, env)
        return run_as_desktop(command, session=session, timeout=timeout, env_extra=env)

    def _call(self, command, remaining, session, env):
        if remaining <= 0:
            raise SensorUnavailable(f"{command[0]} timed out")
        budget = min(self.command_timeout, remaining)
        try:
            result = self._run(command, budget, session, env)
        except subprocess.TimeoutExpired as error:
            raise SensorUnavailable(f"{command[0]} timed out") from error
        except SensorUnavailable:
            raise
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            raise SensorUnavailable(f"{command[0]} failed: {error}") from error
        if getattr(result, "returncode", 1) != 0:
            detail = (
                (getattr(result, "stderr", "") or "").strip()
                or (getattr(result, "stdout", "") or "").strip()
                or f"exited with {result.returncode}"
            )
            raise SensorUnavailable(f"{command[0]} failed: {detail}")
        return getattr(result, "stdout", "") or ""

    def read(self, timeout: float | None = None) -> FocusedWindowState:
        budget = self.timeout if timeout is None else float(timeout)
        deadline = time.monotonic() + budget
        session = self._resolve_session()
        env = self._environment(session)
        active_output = self._call(
            ["xprop", "-root", "_NET_ACTIVE_WINDOW"],
            deadline - time.monotonic(),
            session,
            env,
        )
        try:
            active_id = parse_active_window_id(active_output)
        except SensorUnavailable:
            raise
        except Exception as error:
            raise SensorUnavailable(str(error)) from error
        if active_id is None:
            return FocusedWindowState(False, 0, "", "x11")
        windows_output = self._call(
            ["wmctrl", "-lpGx"],
            deadline - time.monotonic(),
            session,
            env,
        )
        windows = parse_wmctrl_windows(windows_output)
        props_output = self._call(
            [
                "xprop", "-id", f"0x{active_id:x}",
                "_NET_WM_STATE", "_NET_WM_PID",
            ],
            deadline - time.monotonic(),
            session,
            env,
        )
        fullscreen, xprop_pid = parse_fullscreen_properties(props_output)
        mapped_pid, wm_class = windows.get(active_id, (0, ""))
        pid = xprop_pid if xprop_pid is not None else mapped_pid
        return FocusedWindowState(fullscreen, max(0, int(pid or 0)), wm_class, "x11")


class FullscreenSensor:
    """Try the extension sensor first; fall back to X11/EWMH."""

    def __init__(self, *, extension=None, x11=None, logger=LOG, timeout=DEFAULT_TIMEOUT):
        self.extension = extension or ExtensionSensor()
        self.x11 = x11 or X11EwmhSensor()
        self.log = logger
        self.timeout = float(timeout)

    def read(self, timeout: float | None = None) -> FocusedWindowState:
        budget = self.timeout if timeout is None else float(timeout)
        deadline = time.monotonic() + budget
        # Reserve time for the X11 fallback: a hanging extension must not consume
        # the entire caller budget before wmctrl/xprop get a chance to answer.
        extension_budget = max(
            0.0, min(budget * EXTENSION_BUDGET_FRACTION, EXTENSION_BUDGET_CAP)
        )
        errors: list[str] = []
        for name, source in (("extension", self.extension), ("x11", self.x11)):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                errors.append(f"{name}: timed out")
                break
            source_timeout = (
                min(remaining, extension_budget) if name == "extension" else remaining
            )
            try:
                state = source.read(timeout=source_timeout)
            except SensorUnavailable as error:
                errors.append(f"{name}: {error}")
                continue
            except Exception as error:  # noqa: BLE001 - fall back on any sensor failure
                errors.append(f"{name}: {error}")
                continue
            if state is None:
                continue
            if isinstance(state, FocusedWindowState):
                return replace(state, source=state.source or name)
            try:
                return FocusedWindowState(
                    bool(state[0]), max(0, int(state[1])), str(state[2]), name
                )
            except (TypeError, ValueError, IndexError) as error:
                errors.append(f"{name}: invalid sensor result: {error}")
                continue
        raise SensorUnavailable(
            "; ".join(errors) if errors else "no fullscreen sensor available"
        )
