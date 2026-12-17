"""Atomic JSON state storage for policy snapshots and saved system state."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

DEFAULT_STATE_DIR = Path("/run/tm2119-power")
DEFAULT_DATA_DIR = Path("/var/lib/tm2119-power")


def state_dir() -> Path:
    return Path(os.environ.get("TM2119_STATE_DIR", str(DEFAULT_STATE_DIR)))


def data_dir() -> Path:
    return Path(os.environ.get("TM2119_DATA_DIR", str(DEFAULT_DATA_DIR)))


def status_snapshot_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    override = os.environ.get("TM2119_STATE_FILE")
    if override:
        return Path(override)
    return state_dir() / "state.json"


def runtime_state_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    override = os.environ.get("TM2119_RUNTIME_STATE")
    if override:
        return Path(override)
    return data_dir() / "runtime-state.json"


def conflict_state_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    override = os.environ.get("TM2119_CONFLICT_STATE")
    if override:
        return Path(override)
    return data_dir() / "conflict-state.json"


def atomic_write_json(path, data, mode: int = 0o644) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except (FileNotFoundError, NotADirectoryError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


class JsonStateStore:
    """Small atomic JSON document store with dict-style load/save."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self) -> dict:
        data = read_json(self.path)
        return data if isinstance(data, dict) else {}

    def save(self, data: dict) -> None:
        atomic_write_json(self.path, data)

    def update(self, **values) -> dict:
        data = self.load()
        data.update(values)
        self.save(data)
        return data

    def remove(self, key: str) -> dict:
        data = self.load()
        if key in data:
            del data[key]
            self.save(data)
        return data

    def delete(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def runtime_state_store() -> JsonStateStore:
    return JsonStateStore(runtime_state_path())


def conflict_state_store() -> JsonStateStore:
    return JsonStateStore(conflict_state_path())


def write_status_snapshot(snapshot: dict, path=None) -> None:
    atomic_write_json(status_snapshot_path(path), snapshot)


def read_status_snapshot(path=None):
    data = read_json(status_snapshot_path(path))
    return data if isinstance(data, dict) else None
