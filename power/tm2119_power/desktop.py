"""Helpers for running desktop-session operations as the logged-in user."""

from __future__ import annotations

from dataclasses import dataclass
import glob
import os
from pathlib import Path
import pwd
import subprocess

DEFAULT_DESKTOP_USER_FILE = Path("/etc/tm2119-power/desktop-user")


@dataclass(frozen=True)
class DesktopSession:
    uid: int
    username: str
    home: str
    runtime_dir: str
    bus_path: str


def preferred_desktop_username() -> str | None:
    override = os.environ.get("TM2119_DESKTOP_USER")
    if override:
        return override
    path = Path(os.environ.get("TM2119_DESKTOP_USER_FILE", str(DEFAULT_DESKTOP_USER_FILE)))
    try:
        name = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return name or None


def preferred_desktop_home() -> str | None:
    username = preferred_desktop_username()
    if not username:
        return None
    try:
        return pwd.getpwnam(username).pw_dir
    except KeyError:
        return None


def desktop_sessions(uid: int | None = None) -> list[DesktopSession]:
    sessions: list[DesktopSession] = []
    preferred = preferred_desktop_username()
    for bus in sorted(glob.glob("/run/user/[0-9]*/bus")):
        runtime_dir = str(Path(bus).parent)
        try:
            session_uid = int(Path(runtime_dir).name)
        except ValueError:
            continue
        if session_uid < 1000:
            continue
        if uid is not None and session_uid != uid:
            continue
        try:
            user = pwd.getpwuid(session_uid)
        except KeyError:
            continue
        if preferred and uid is None and user.pw_name != preferred:
            continue
        sessions.append(DesktopSession(
            uid=session_uid,
            username=user.pw_name,
            home=user.pw_dir,
            runtime_dir=runtime_dir,
            bus_path=bus,
        ))
    if not sessions and uid is None and preferred:
        try:
            user = pwd.getpwnam(preferred)
        except KeyError:
            return sessions
        runtime_dir = f"/run/user/{user.pw_uid}"
        sessions.append(DesktopSession(
            uid=user.pw_uid,
            username=user.pw_name,
            home=user.pw_dir,
            runtime_dir=runtime_dir,
            bus_path=f"{runtime_dir}/bus",
        ))
    return sessions


def session_env(session: DesktopSession, base: dict | None = None) -> dict:
    env = dict(base if base is not None else {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
    })
    env.update({
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={session.bus_path}",
        "XDG_RUNTIME_DIR": session.runtime_dir,
        "HOME": session.home,
        "USER": session.username,
        "LOGNAME": session.username,
    })
    return env


def run_as_desktop(
    command: list[str],
    *,
    session: DesktopSession | None = None,
    uid: int | None = None,
    check: bool = False,
    timeout: float = 10,
    capture: bool = True,
    env_extra: dict | None = None,
) -> subprocess.CompletedProcess:
    if session is None:
        sessions = desktop_sessions(uid)
        if not sessions:
            raise RuntimeError("no desktop session available")
        session = sessions[0]
    env = session_env(session, os.environ.copy() if os.geteuid() == session.uid else None)
    if env_extra:
        env.update(env_extra)
    euid = os.geteuid()

    def demote():
        os.setgroups([])
        os.setgid(pwd.getpwuid(session.uid).pw_gid)
        os.setuid(session.uid)

    kwargs = dict(
        env=env,
        check=check,
        timeout=timeout,
        capture_output=capture,
        text=True,
    )
    if euid == 0 and session.uid != 0:
        kwargs["preexec_fn"] = demote
    return subprocess.run(command, **kwargs)
