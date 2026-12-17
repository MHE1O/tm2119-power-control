"""Steam game and performance-app activity detection through systemd scopes."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import time

STEAM_SCOPE_PATTERNS = (
    re.compile(r"^app-gnome-steam-.*\.scope$", re.IGNORECASE),
    re.compile(r"^app-flatpak-com\.valvesoftware\.Steam-.*\.scope$", re.IGNORECASE),
)

# Steam client/helper and Proton system-helper processes that can carry game
# metadata in their environment or command line but are not the game itself.
DEFAULT_IGNORED_STEAM_PROCESSES = frozenset({
    "steam",
    "steamwebhelper",
    "steam-runtime-launcher-service",
    "steam-launch-wrapper",
    "reaper",
    "pressure-vessel",
    "pv-bwrap",
    "bwrap",
    "proton",
    "protonfixes",
    "wineserver",
})

_STEAM_LAUNCH_RE = re.compile(r"SteamLaunch\s+AppId=(\d+)")
_SCOPE_PID_RE = re.compile(r"^(.*)-(\d+)$")
_USER_SLICE_UID_RE = re.compile(r"user-(\d+)\.slice")
_SYSTEMD_ESCAPE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")


@dataclass(frozen=True)
class SteamActivity:
    active: bool
    app_ids: tuple[str, ...] = ()
    pids: tuple[int, ...] = ()
    uids: tuple[int, ...] = ()
    used_fallback: bool = False


@dataclass(frozen=True)
class PerfActivity:
    active: bool
    matched_apps: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    scanned: bool = True


def _app_slice_dirs(cgroup_root) -> list[Path]:
    root = Path(cgroup_root)
    directories: list[Path] = []
    try:
        for candidate in root.glob("user.slice/user-*/user@*/app.slice"):
            if candidate.is_dir():
                directories.append(candidate)
    except OSError:
        pass
    if not directories:
        try:
            if root.is_dir() and (
                root.name == "app.slice"
                or any(child.is_dir() and child.name.endswith(".scope") for child in root.iterdir())
            ):
                directories.append(root)
        except OSError:
            pass
    return directories


def _scope_pids(scope_dir: Path) -> tuple[int, ...]:
    path = scope_dir / "cgroup.procs"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ()
    pids = []
    for line in text.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return tuple(pids)


def _scope_uid(scope_dir: Path) -> int | None:
    for part in scope_dir.parts:
        match = _USER_SLICE_UID_RE.match(part)
        if match:
            return int(match.group(1))
    return None


def _iter_scopes(cgroup_root):
    for app_slice in _app_slice_dirs(cgroup_root):
        try:
            entries = list(app_slice.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.name.endswith(".scope") or not entry.is_dir():
                continue
            yield entry, _scope_pids(entry), _scope_uid(entry)


def _read_proc_bytes(proc_root, pid: int, name: str) -> bytes:
    try:
        return (Path(proc_root) / str(pid) / name).read_bytes()
    except OSError:
        return b""


def _decode_cmdline(raw: bytes) -> list[str]:
    if not raw:
        return []
    parts = raw.split(b"\0")
    if parts and parts[-1] == b"":
        parts = parts[:-1]
    return [part.decode("utf-8", "replace") for part in parts]


def is_ignored_process(
    comm: str,
    args: list[str],
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
) -> bool:
    ignored = {name.lower() for name in ignored_names}
    names = {comm.strip().lower()}
    for arg in args:
        base = os.path.basename(arg).lower()
        if base:
            names.add(base)
    return bool(names & ignored)


def steam_app_ids_for_process(
    proc_root,
    pid: int,
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
) -> tuple[str, ...]:
    comm = _read_proc_bytes(proc_root, pid, "comm").decode("utf-8", "replace").strip()
    cmdline_raw = _read_proc_bytes(proc_root, pid, "cmdline")
    args = _decode_cmdline(cmdline_raw)
    if is_ignored_process(comm, args, ignored_names):
        return ()
    environ_raw = _read_proc_bytes(proc_root, pid, "environ")
    app_ids: list[str] = []
    for entry in environ_raw.split(b"\0"):
        if b"=" not in entry:
            continue
        key_raw, value_raw = entry.split(b"=", 1)
        key = key_raw.decode("utf-8", "replace")
        if key not in ("SteamAppId", "SteamGameId"):
            continue
        value = value_raw.decode("utf-8", "replace").strip()
        if value.isdigit() and int(value) > 0 and value not in app_ids:
            app_ids.append(value)
    cmdline_text = " ".join(args)
    for match in _STEAM_LAUNCH_RE.finditer(cmdline_text):
        value = match.group(1)
        if int(value) > 0 and value not in app_ids:
            app_ids.append(value)
    return tuple(app_ids)


class SteamScanner:
    def __init__(
        self,
        cgroup_root="/sys/fs/cgroup",
        proc_root="/proc",
        ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
    ):
        self.cgroup_root = Path(cgroup_root)
        self.proc_root = Path(proc_root)
        self.ignored_names = frozenset(ignored_names)

    def scan(self) -> SteamActivity:
        scopes = list(_iter_scopes(self.cgroup_root))
        steam_scopes = [
            item for item in scopes
            if any(pattern.match(item[0].name) for pattern in STEAM_SCOPE_PATTERNS)
        ]
        target_scopes = steam_scopes if steam_scopes else scopes
        used_fallback = not bool(steam_scopes)
        app_ids: list[str] = []
        pids_found: list[int] = []
        uids_found: list[int] = []
        for scope_dir, pids, uid in target_scopes:
            for pid in pids:
                markers = steam_app_ids_for_process(
                    self.proc_root, pid, self.ignored_names
                )
                if not markers:
                    continue
                if pid not in pids_found:
                    pids_found.append(pid)
                if uid is not None and uid not in uids_found:
                    uids_found.append(uid)
                for marker in markers:
                    if marker not in app_ids:
                        app_ids.append(marker)
        return SteamActivity(
            active=bool(pids_found),
            app_ids=tuple(app_ids),
            pids=tuple(pids_found),
            uids=tuple(uids_found),
            used_fallback=used_fallback,
        )


class SteamActivityTracker:
    def __init__(self, scanner, grace_seconds: float = 3.0, clock=time.monotonic):
        self.scanner = scanner
        self.grace_seconds = grace_seconds
        self.clock = clock
        self.active = False
        self.app_ids: tuple[str, ...] = ()
        self.pids: tuple[int, ...] = ()
        self.uids: tuple[int, ...] = ()
        self.used_fallback = False
        self._empty_since: float | None = None

    def set_grace(self, seconds: float) -> None:
        self.grace_seconds = max(0.0, float(seconds))

    def reset(self) -> None:
        self.active = False
        self.app_ids = ()
        self.pids = ()
        self.uids = ()
        self.used_fallback = False
        self._empty_since = None

    def update(self, now: float | None = None, result: SteamActivity | None = None) -> bool:
        if now is None:
            now = self.clock()
        if result is None:
            result = self.scanner.scan()
        if result.active:
            self.active = True
            self.app_ids = result.app_ids
            self.pids = result.pids
            self.uids = result.uids
            self.used_fallback = result.used_fallback
            self._empty_since = None
        elif self.active:
            if self._empty_since is None:
                self._empty_since = now
            if now - self._empty_since >= self.grace_seconds:
                self.reset()
        else:
            self._empty_since = None
        return self.active


def _unescape_systemd_name(value: str) -> str:
    def replace(match):
        return chr(int(match.group(1), 16))

    return _SYSTEMD_ESCAPE_RE.sub(replace, value)


def _scope_app_id(scope_name: str) -> str | None:
    if not scope_name.startswith("app-") or not scope_name.endswith(".scope"):
        return None
    stem = scope_name[len("app-"):-len(".scope")]
    match = _SCOPE_PID_RE.match(stem)
    if match:
        stem = match.group(1)
    if stem.startswith("flatpak-"):
        return _unescape_systemd_name(stem[len("flatpak-"):])
    if stem.startswith("gnome-"):
        return _unescape_systemd_name(stem[len("gnome-"):])
    return _unescape_systemd_name(stem)


class PerfAppDetector:
    """Match configured desktop app IDs against exact systemd app-slice scopes."""

    def __init__(
        self,
        app_ids=(),
        *,
        cgroup_root="/sys/fs/cgroup",
        desktop_dirs=None,
        home=None,
    ):
        self.app_ids = tuple(app_ids or ())
        self.cgroup_root = Path(cgroup_root)
        if desktop_dirs is None:
            home_path = Path(home or os.environ.get("HOME", "/root"))
            desktop_dirs = [
                home_path / ".local/share/applications",
                Path("/usr/local/share/applications"),
                Path("/usr/share/applications"),
                home_path / ".local/share/flatpak/exports/share/applications",
                Path("/var/lib/flatpak/exports/share/applications"),
            ]
        self.desktop_dirs = [Path(path) for path in desktop_dirs]
        self._resolved_cache: dict[str, set[str]] = {}

    def set_app_ids(self, app_ids) -> None:
        new_ids = tuple(app_ids or ())
        if new_ids != self.app_ids:
            self.app_ids = new_ids
            self._resolved_cache.clear()

    @staticmethod
    def _parse_desktop_metadata(path: Path) -> dict:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        values = {}
        in_entry = False
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                in_entry = line == "[Desktop Entry]"
                continue
            if not in_entry or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
        return values

    def resolve_candidates(self, app_id: str) -> set[str]:
        if app_id in self._resolved_cache:
            return self._resolved_cache[app_id]
        normalized = app_id[:-8] if app_id.endswith(".desktop") else app_id
        candidates = {app_id, normalized}
        filename = app_id if app_id.endswith(".desktop") else f"{normalized}.desktop"
        for directory in self.desktop_dirs:
            path = directory / filename
            if not path.is_file():
                # Some Flatpak exports may use the un-suffixed configured ID.
                alt = directory / normalized
                if alt.is_file():
                    path = alt
                else:
                    continue
            metadata = self._parse_desktop_metadata(path)
            flatpak_id = metadata.get("X-Flatpak")
            if flatpak_id:
                candidates.add(flatpak_id)
            if path.name.endswith(".desktop"):
                candidates.add(path.name[:-8])
            candidates.add(normalized)
            break
        self._resolved_cache[app_id] = candidates
        return candidates

    def scan(self) -> PerfActivity:
        if not self.app_ids:
            return PerfActivity(False, (), (), scanned=False)
        id_map: dict[str, list[str]] = {}
        for configured in self.app_ids:
            for candidate in self.resolve_candidates(configured):
                id_map.setdefault(candidate, [])
                if configured not in id_map[candidate]:
                    id_map[candidate].append(configured)
        matched: list[str] = []
        matched_scopes: list[str] = []
        for scope_dir, pids, _uid in _iter_scopes(self.cgroup_root):
            if not pids:
                continue
            app_id = _scope_app_id(scope_dir.name)
            if app_id is None:
                continue
            if app_id not in id_map:
                continue
            for configured in id_map[app_id]:
                if configured not in matched:
                    matched.append(configured)
            if scope_dir.name not in matched_scopes:
                matched_scopes.append(scope_dir.name)
        return PerfActivity(
            active=bool(matched),
            matched_apps=tuple(matched),
            scopes=tuple(matched_scopes),
            scanned=True,
        )
