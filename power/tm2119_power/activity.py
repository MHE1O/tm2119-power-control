"""Optimizulina game activity and performance-app detection through systemd scopes."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import time

import optimizulina
from optimizulina import (
    DEFAULT_IGNORED_STEAM_PROCESSES,
    DetectionSettingsCache,
    is_ignored_process,
    steam_app_ids_for_process,
)


@dataclass(frozen=True)
class SteamActivity:
    active: bool
    app_ids: tuple[str, ...] = ()
    pids: tuple[int, ...] = ()
    uids: tuple[int, ...] = ()
    used_fallback: bool = False
    scopes: tuple[str, ...] = ()
    pid_scopes: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class PerfActivity:
    active: bool
    matched_apps: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    scanned: bool = True


class SteamScanner:
    """Steam marker/fallback scanner retaining the historical scan semantics."""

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
        result = optimizulina.scan_steam_markers(
            self.cgroup_root,
            self.proc_root,
            ignored_names=self.ignored_names,
        )
        return SteamActivity(
            active=result.active,
            app_ids=result.app_ids,
            pids=result.pids,
            uids=result.uids,
            used_fallback=result.used_fallback,
            scopes=result.scopes,
        )


class UnifiedGameScanner:
    """Single Optimizulina game scanner combining Steam markers and shared rules."""

    def __init__(
        self,
        cgroup_root="/sys/fs/cgroup",
        proc_root="/proc",
        *,
        ignored_names=DEFAULT_IGNORED_STEAM_PROCESSES,
        settings_path=None,
        settings_cache=None,
        app_slice_dirs=None,
        steam_scanner=None,
    ):
        self.cgroup_root = Path(cgroup_root)
        self.proc_root = Path(proc_root)
        self.ignored_names = frozenset(ignored_names)
        self.settings_cache = settings_cache or DetectionSettingsCache(settings_path)
        self.app_slice_dirs = app_slice_dirs
        self.steam_scanner = steam_scanner or SteamScanner(
            self.cgroup_root, self.proc_root, self.ignored_names
        )

    def scan(self) -> SteamActivity:
        steam = self.steam_scanner.scan()
        settings = self.settings_cache.get()
        detected = optimizulina.detect_games(
            self.cgroup_root,
            self.proc_root,
            settings=settings,
            app_slice_dirs=self.app_slice_dirs,
            ignored_names=self.ignored_names,
        )
        scopes: list[str] = list(steam.scopes)
        for name in detected.game_scopes:
            if name not in scopes:
                scopes.append(name)
        app_ids: list[str] = list(steam.app_ids)
        for marker in detected.app_ids:
            if marker not in app_ids:
                app_ids.append(marker)
        pids: list[int] = list(steam.pids)
        for pid in detected.pids:
            if pid not in pids:
                pids.append(pid)
        uids: list[int] = list(steam.uids)
        for uid in detected.uids:
            if uid not in uids:
                uids.append(uid)
        pid_scopes: list[tuple[int, str]] = list(detected.pid_scopes)
        mapped = {pid for pid, _scope in pid_scopes}
        for pid in steam.pids:
            if pid in mapped:
                continue
            if len(scopes) == 1:
                pid_scopes.append((pid, scopes[0]))
                mapped.add(pid)
        return SteamActivity(
            active=bool(steam.active or detected.active),
            app_ids=tuple(app_ids),
            pids=tuple(pids),
            uids=tuple(uids),
            used_fallback=bool(steam.active and steam.used_fallback),
            scopes=tuple(scopes),
            pid_scopes=tuple(pid_scopes),
        )


class SteamActivityTracker:
    """Grace tracker shared by all Optimizulina game detection sources."""

    def __init__(self, scanner, grace_seconds: float = 3.0, clock=time.monotonic):
        self.scanner = scanner
        self.grace_seconds = grace_seconds
        self.clock = clock
        self.active = False
        self.app_ids: tuple[str, ...] = ()
        self.pids: tuple[int, ...] = ()
        self.uids: tuple[int, ...] = ()
        self.scopes: tuple[str, ...] = ()
        self.pid_scopes: tuple[tuple[int, str], ...] = ()
        self.used_fallback = False
        self._empty_since: float | None = None

    def set_grace(self, seconds: float) -> None:
        self.grace_seconds = max(0.0, float(seconds))

    def reset(self) -> None:
        self.active = False
        self.app_ids = ()
        self.pids = ()
        self.uids = ()
        self.scopes = ()
        self.pid_scopes = ()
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
            self.scopes = tuple(getattr(result, "scopes", ()) or ())
            self.pid_scopes = tuple(getattr(result, "pid_scopes", ()) or ())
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


def _scope_app_id(scope_name: str) -> str | None:
    return optimizulina.scope_app_id(scope_name)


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
        for scope_dir, pids, _uid in optimizulina.iter_scopes(self.cgroup_root):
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
