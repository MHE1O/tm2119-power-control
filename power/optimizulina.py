"""Canonical Optimizulina game detection shared by power and dmem-priority."""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import os
from pathlib import Path
import re
import shlex

DEFAULT_CONF_PATH = Path("/etc/dmem-priority.conf")
CONF_ENV = "TM2119_OPTIMIZULINA_CONF"

# Scope globs shared by both services. Steam client scopes are intentionally
# absent: they are games only while they contain a marked game process.
DEFAULT_GAME_GLOBS = (
    # Steam per-game scopes. The Steam client scope (app-gnome-steam-*) is
    # not a game by itself.
    "app-steam-app*-*.scope",
    "app-steam-[0-9]*-*.scope",
    # Launchers; games launched from these scopes get the same scope.
    "app-gnome-lutris-*.scope", "app-lutris-*.scope",
    "app-gnome-heroic-*.scope", "app-heroic-*.scope",
    "app-gnome-bottles-*.scope", "app-bottles-*.scope",
    "app-gnome-gamescope-*.scope", "app-gamescope-*.scope",
)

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

# Helper-only processes that never make a scope an Optimizulina game, even
# when a launcher glob matches the scope or a Wine/Proton-looking name is used.
DEFAULT_HELPER_PROCESSES = DEFAULT_IGNORED_STEAM_PROCESSES | frozenset({
    "wineboot",
    "winecfg",
    "winetricks",
    "lutris-wrapper",
    "heroic-wrapper",
    "bottles-wrapper",
})

_STEAM_LAUNCH_RE = re.compile(r"SteamLaunch\s+AppId=(\d+)")
_USER_SLICE_UID_RE = re.compile(r"user-(\d+)\.slice")
_APP_SLICE_SCOPE_RE = re.compile(r"(?:^|/)app\.slice/([^/]+\.scope)(?:/|$)")
_SYSTEMD_ESCAPE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")

_WINE_HELPER_NAMES = frozenset({
    "wineserver",
    "wineboot",
    "winecfg",
    "winetricks",
})
_PROTON_HELPER_NAMES = frozenset({
    "proton",
    "protonfixes",
    "protonfixes-daemon",
    "proton-ge",
    "protonup",
    "protonup-qt",
})


@dataclass(frozen=True)
class DetectionSettings:
    extra_game_globs: tuple[str, ...] = ()
    detect_wine_proton: bool = True

    @property
    def game_globs(self) -> tuple[str, ...]:
        return DEFAULT_GAME_GLOBS + tuple(self.extra_game_globs)


@dataclass(frozen=True)
class GameScope:
    name: str
    path: str
    pids: tuple[int, ...] = ()
    uid: int | None = None
    app_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class GameDetectionResult:
    active: bool = False
    game_scopes: tuple[str, ...] = ()
    scope_paths: tuple[str, ...] = ()
    app_ids: tuple[str, ...] = ()
    pids: tuple[int, ...] = ()
    uids: tuple[int, ...] = ()
    pid_scopes: tuple[tuple[int, str], ...] = ()
    used_fallback: bool = False
    scopes: tuple[GameScope, ...] = ()


@dataclass(frozen=True)
class SteamMarkerScan:
    active: bool = False
    app_ids: tuple[str, ...] = ()
    pids: tuple[int, ...] = ()
    uids: tuple[int, ...] = ()
    scopes: tuple[str, ...] = ()
    used_fallback: bool = False


def _resolve_conf_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    return Path(os.environ.get(CONF_ENV, str(DEFAULT_CONF_PATH)))


def _parse_bool(value: str, default: bool = True) -> bool:
    lowered = value.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    return default


def load_detection_settings(path=None) -> DetectionSettings:
    """Load shared detection settings from /etc/dmem-priority.conf.

    Only EXTRA_GAME_GLOBS and DETECT_WINE_PROTON belong to the shared detector;
    PROTECT_MIB stays dmem-only. Missing/invalid values fall back to defaults.
    """
    target = _resolve_conf_path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        text = ""
    extra: list[str] = []
    detect_wine = True
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "EXTRA_GAME_GLOBS":
            raw_globs = value
            if (
                len(raw_globs) >= 2
                and raw_globs[0] == raw_globs[-1]
                and raw_globs[0] in ("'", '"')
            ):
                raw_globs = raw_globs[1:-1]
            try:
                items = shlex.split(raw_globs)
            except ValueError:
                continue
            for item in items:
                item = item.strip()
                if item and item not in extra:
                    extra.append(item)
        elif key == "DETECT_WINE_PROTON":
            detect_wine = _parse_bool(value, default=True)
    return DetectionSettings(tuple(extra), detect_wine)


class DetectionSettingsCache:
    """Reload detection settings when the config file mtime/size changes."""

    def __init__(self, path=None, loader=load_detection_settings):
        self._path = path
        self._loader = loader
        self._signature = None
        self._settings = DetectionSettings()

    @property
    def path(self) -> Path:
        return _resolve_conf_path(self._path)

    def get(self, *, force: bool = False) -> DetectionSettings:
        target = self.path
        try:
            stat = target.stat()
            signature = (str(target), stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = (str(target), None, None)
        if force or signature != self._signature:
            self._settings = self._loader(target)
            self._signature = signature
        return self._settings

    def reload(self) -> DetectionSettings:
        return self.get(force=True)


def _app_slice_dirs(cgroup_root, app_slice_dirs=None) -> list[Path]:
    if app_slice_dirs is not None:
        return [Path(path) for path in app_slice_dirs if Path(path).is_dir()]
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
                or any(
                    child.is_dir() and child.name.endswith(".scope")
                    for child in root.iterdir()
                )
            ):
                directories.append(root)
        except OSError:
            pass
    return directories


def scope_pids(scope_dir: Path) -> tuple[int, ...]:
    path = Path(scope_dir) / "cgroup.procs"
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


def scope_uid(scope_dir: Path) -> int | None:
    for part in Path(scope_dir).parts:
        match = _USER_SLICE_UID_RE.match(part)
        if match:
            return int(match.group(1))
    return None


def iter_scopes(cgroup_root, app_slice_dirs=None):
    """Yield (scope_dir, pids, uid) for every app-slice scope directory."""
    for app_slice in _app_slice_dirs(cgroup_root, app_slice_dirs):
        try:
            entries = list(app_slice.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.name.endswith(".scope") or not entry.is_dir():
                continue
            yield entry, scope_pids(entry), scope_uid(entry)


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


def read_process_info(proc_root, pid: int) -> tuple[str, list[str]]:
    comm = _read_proc_bytes(proc_root, pid, "comm").decode("utf-8", "replace").strip()
    args = _decode_cmdline(_read_proc_bytes(proc_root, pid, "cmdline"))
    return comm, args


def _process_names(comm: str, args: list[str]) -> set[str]:
    names = {comm.strip().lower()} if comm.strip() else set()
    for arg in args:
        base = os.path.basename(arg).lower()
        if base:
            names.add(base)
    return names


def _has_protonfixes_path(args: list[str]) -> bool:
    for arg in args:
        for part in arg.lower().replace("\\", "/").split("/"):
            if part.startswith("protonfixes"):
                return True
    return False


def is_ignored_process(
    comm: str,
    args: list[str],
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
) -> bool:
    ignored = {name.lower() for name in ignored_names}
    if _process_names(comm, args) & ignored:
        return True
    return _has_protonfixes_path(args)


def is_helper_process(
    comm: str,
    args: list[str],
    helper_names=DEFAULT_HELPER_PROCESSES,
) -> bool:
    return is_ignored_process(comm, args, helper_names)


def is_wine_proton_game_process(
    comm: str,
    args: list[str],
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
) -> bool:
    """True for Wine/Proton game processes, excluding helpers/ProtonFixes."""
    if is_ignored_process(comm, args, ignored_names) or _has_protonfixes_path(args):
        return False
    names = _process_names(comm, args)
    for name in names:
        if name.startswith("wine"):
            if name in _WINE_HELPER_NAMES or name.startswith("wineserver"):
                continue
            return True
        if name.startswith("proton"):
            if name in _PROTON_HELPER_NAMES or name.startswith("protonfixes"):
                continue
            return True
    return False


def steam_app_ids_for_process(
    proc_root,
    pid: int,
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
) -> tuple[str, ...]:
    comm, args = read_process_info(proc_root, pid)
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


def _unescape_systemd_name(value: str) -> str:
    def replace(match):
        return chr(int(match.group(1), 16))

    return _SYSTEMD_ESCAPE_RE.sub(replace, value)


def is_steam_named_scope(scope_name: str) -> bool:
    return any(pattern.match(scope_name) for pattern in STEAM_SCOPE_PATTERNS)


def _marker_scan(
    cgroup_root,
    proc_root,
    *,
    app_slice_dirs=None,
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
) -> dict:
    scopes = list(iter_scopes(cgroup_root, app_slice_dirs))
    steam_scopes = [item for item in scopes if is_steam_named_scope(item[0].name)]
    target_scopes = steam_scopes if steam_scopes else scopes
    used_fallback = not bool(steam_scopes)
    app_ids: list[str] = []
    pids_found: list[int] = []
    uids_found: list[int] = []
    scope_names: list[str] = []
    for scope_dir, pids, uid in target_scopes:
        scope_has_marker = False
        for pid in pids:
            markers = steam_app_ids_for_process(proc_root, pid, ignored_names)
            if not markers:
                continue
            scope_has_marker = True
            if pid not in pids_found:
                pids_found.append(pid)
            if uid is not None and uid not in uids_found:
                uids_found.append(uid)
            for marker in markers:
                if marker not in app_ids:
                    app_ids.append(marker)
        if scope_has_marker and scope_dir.name not in scope_names:
            scope_names.append(scope_dir.name)
    return {
        "active": bool(pids_found),
        "app_ids": tuple(app_ids),
        "pids": tuple(pids_found),
        "uids": tuple(uids_found),
        "scopes": tuple(scope_names),
        "used_fallback": used_fallback,
    }


def scan_steam_markers(cgroup_root, proc_root, **kwargs) -> SteamMarkerScan:
    data = _marker_scan(cgroup_root, proc_root, **kwargs)
    return SteamMarkerScan(**data)


def detect_games(
    cgroup_root="/sys/fs/cgroup",
    proc_root="/proc",
    *,
    settings: DetectionSettings | None = None,
    settings_cache: DetectionSettingsCache | None = None,
    app_slice_dirs=None,
    ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
    helper_names=DEFAULT_HELPER_PROCESSES,
) -> GameDetectionResult:
    """Detect the unified Optimizulina game set across app-slice scopes."""
    if settings is None:
        if settings_cache is not None:
            settings = settings_cache.get()
        else:
            settings = load_detection_settings()
    all_scopes = list(iter_scopes(cgroup_root, app_slice_dirs))
    has_steam_scope = any(is_steam_named_scope(item[0].name) for item in all_scopes)
    found: list[GameScope] = []
    app_ids: list[str] = []
    pids_found: list[int] = []
    uids_found: list[int] = []
    pid_scope_pairs: list[tuple[int, str]] = []
    for scope_dir, pids, uid in all_scopes:
        if not pids:
            continue
        scope_markers: list[str] = []
        scope_has_wine_proton = False
        helper_only = True
        for pid in pids:
            comm, args = read_process_info(proc_root, pid)
            if not is_helper_process(comm, args, helper_names):
                helper_only = False
            markers = steam_app_ids_for_process(proc_root, pid, ignored_names)
            if markers:
                scope_markers.extend(m for m in markers if m not in scope_markers)
            if settings.detect_wine_proton and is_wine_proton_game_process(
                comm, args, ignored_names
            ):
                scope_has_wine_proton = True
        glob_match = any(
            fnmatch.fnmatchcase(scope_dir.name, glob)
            for glob in settings.game_globs
        )
        if helper_only:
            continue
        reasons: list[str] = []
        if scope_markers:
            reasons.append("steam-marker")
        if scope_has_wine_proton:
            reasons.append("wine-proton")
        if glob_match:
            reasons.append("glob")
        if not reasons:
            continue
        scope_app_ids = tuple(scope_markers)
        for marker in scope_app_ids:
            if marker not in app_ids:
                app_ids.append(marker)
        for pid in pids:
            if pid not in pids_found:
                pids_found.append(pid)
            pid_scope_pairs.append((pid, scope_dir.name))
        if uid is not None and uid not in uids_found:
            uids_found.append(uid)
        found.append(GameScope(
            name=scope_dir.name,
            path=str(scope_dir),
            pids=tuple(pids),
            uid=uid,
            app_ids=scope_app_ids,
            reasons=tuple(reasons),
        ))
    found.sort(key=lambda item: item.name)
    game_scopes = tuple(item.name for item in found)
    scope_paths = tuple(item.path for item in found)
    return GameDetectionResult(
        active=bool(found),
        game_scopes=game_scopes,
        scope_paths=scope_paths,
        app_ids=tuple(app_ids),
        pids=tuple(pids_found),
        uids=tuple(uids_found),
        pid_scopes=tuple(pid_scope_pairs),
        used_fallback=not has_steam_scope,
        scopes=tuple(found),
    )


def detect_game_scopes(cgroup_root="/sys/fs/cgroup", proc_root="/proc", **kwargs) -> tuple[str, ...]:
    return detect_games(cgroup_root, proc_root, **kwargs).game_scopes


def pid_to_scope(pid: int, proc_root="/proc") -> str | None:
    """Map a PID to its systemd app-slice scope name via /proc/<pid>/cgroup."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    try:
        text = (Path(proc_root) / str(pid) / "cgroup").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return None
    for line in text.splitlines():
        match = _APP_SLICE_SCOPE_RE.search(line)
        if match:
            return match.group(1)
    return None


def pid_uid(pid: int, proc_root="/proc") -> int | None:
    """Return the desktop user UID owning a PID (cgroup path or stat)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    path = Path(proc_root) / str(pid)
    try:
        text = (path / "cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    match = _USER_SLICE_UID_RE.search(text)
    if match:
        return int(match.group(1))
    try:
        return int(path.stat().st_uid)
    except OSError:
        return None


def scope_app_id(scope_name: str) -> str | None:
    """Decode the desktop app ID embedded in a systemd app-slice scope name."""
    if not scope_name.startswith("app-") or not scope_name.endswith(".scope"):
        return None
    stem = scope_name[len("app-"):-len(".scope")]
    match = re.match(r"^(.*)-(\d+)$", stem)
    if match:
        stem = match.group(1)
    if stem.startswith("flatpak-"):
        return _unescape_systemd_name(stem[len("flatpak-"):])
    if stem.startswith("gnome-"):
        return _unescape_systemd_name(stem[len("gnome-"):])
    return _unescape_systemd_name(stem)
