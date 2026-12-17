"""Game idle/screensaver inhibition for the active Steam desktop user."""

from __future__ import annotations

import logging
import os
import select
import subprocess
import sys
import time

from .desktop import desktop_sessions, session_env

LOG = logging.getLogger("tm2119-power")

SESSION_INHIBIT_IDLE = 8
SESSION_INHIBIT_SCREENSAVER = 16
INHIBIT_FLAGS = SESSION_INHIBIT_IDLE | SESSION_INHIBIT_SCREENSAVER


class InhibitionUnavailable(RuntimeError):
    """Raised when no idle/screensaver inhibition interface is available."""


def session_inhibit_helper() -> int:
    """Run as the desktop user and hold a GNOME SessionManager inhibitor."""
    import signal

    import dbus

    bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
    cookie = None
    try:
        session = dbus.Interface(
            bus.get_object(
                "org.gnome.SessionManager", "/org/gnome/SessionManager"
            ),
            "org.gnome.SessionManager",
        )
        cookie_value = session.Inhibit(
            "tm2119-power-profile",
            dbus.UInt32(0),
            "Steam game active",
            dbus.UInt32(INHIBIT_FLAGS),
        )
        cookie = int(cookie_value)

        def stop_handler(_signum, _frame):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, stop_handler)
        signal.signal(signal.SIGINT, stop_handler)
        print(f"COOKIE {cookie}", flush=True)
        try:
            sys.stdin.readline()
        except Exception:
            pass
    finally:
        if cookie is not None:
            try:
                session.Uninhibit(dbus.UInt32(cookie))
            except Exception:
                pass
        try:
            bus.close()
        except Exception:
            pass
    return 0


class DbusInhibitionClient:
    """Acquire logind idle and GNOME SessionManager idle/screensaver inhibitors."""

    def __init__(self, system_bus=None, session_bus_factory=None):
        self._system_bus = system_bus
        self._session_bus_factory = session_bus_factory

    def _get_system_bus(self):
        if self._system_bus is not None:
            return self._system_bus
        import dbus

        return dbus.SystemBus()

    def _acquire_session(self, uid):
        sessions = desktop_sessions(uid)
        if not sessions:
            raise RuntimeError("no desktop session bus available")
        session = sessions[0]
        env = session_env(session)
        env["PYTHONPATH"] = os.environ.get(
            "PYTHONPATH", "/usr/local/lib/tm2119-power"
        )
        command = [
            sys.executable,
            "-c",
            "from tm2119_power.inhibit import session_inhibit_helper; "
            "raise SystemExit(session_inhibit_helper())",
        ]
        kwargs = {
            "env": env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if os.geteuid() == 0 and session.uid != 0:
            import pwd

            def demote():
                os.setgroups([])
                os.setgid(pwd.getpwuid(session.uid).pw_gid)
                os.setuid(session.uid)

            kwargs["preexec_fn"] = demote
        proc = subprocess.Popen(command, **kwargs)
        ready, _, _ = select.select([proc.stdout], [], [], 8.0)
        if not ready:
            proc.kill()
            stderr = proc.stderr.read().strip()
            proc.wait()
            raise RuntimeError(f"session inhibition helper timed out: {stderr}")
        line = proc.stdout.readline().strip()
        if not line.startswith("COOKIE "):
            stderr = proc.stderr.read().strip()
            proc.wait()
            raise RuntimeError(f"session inhibition helper failed: {stderr or line}")
        cookie = int(line.split(" ", 1)[1])
        return {"proc": proc, "cookie": cookie}

    def acquire(self, uid=None):
        import dbus

        handles = {
            "logind_fd": None,
            "session_proc": None,
            "session_cookie": None,
        }
        errors = []
        try:
            bus = self._get_system_bus()
            manager = dbus.Interface(
                bus.get_object(
                    "org.freedesktop.login1", "/org/freedesktop/login1"
                ),
                "org.freedesktop.login1.Manager",
            )
            result = manager.Inhibit(
                "idle",
                "tm2119-power-profile",
                "Steam game active",
                "block",
            )
            if hasattr(result, "take"):
                fd = result.take()
            elif hasattr(result, "get"):
                fd = result.get()
            else:
                fd = int(result)
            handles["logind_fd"] = fd
        except Exception as error:  # noqa: BLE001 - D-Bus failures are non-fatal
            errors.append(f"logind idle inhibition failed: {error}")

        try:
            if self._session_bus_factory is not None:
                # Injection hook for callers/tests; default uses the user helper.
                session_bus = self._session_bus_factory(uid)
                session = dbus.Interface(
                    session_bus.get_object(
                        "org.gnome.SessionManager", "/org/gnome/SessionManager"
                    ),
                    "org.gnome.SessionManager",
                )
                cookie = session.Inhibit(
                    "tm2119-power-profile",
                    dbus.UInt32(0),
                    "Steam game active",
                    dbus.UInt32(INHIBIT_FLAGS),
                )
                handles["session_bus"] = session_bus
                handles["session_cookie"] = int(cookie)
            else:
                acquired = self._acquire_session(uid)
                handles["session_proc"] = acquired["proc"]
                handles["session_cookie"] = acquired["cookie"]
        except Exception as error:  # noqa: BLE001
            errors.append(f"session idle/screensaver inhibition failed: {error}")

        if handles["logind_fd"] is None and handles["session_proc"] is None and handles.get("session_cookie") is None:
            raise InhibitionUnavailable("; ".join(errors) or "no inhibition interface")
        for message in errors:
            LOG.warning("Partial inhibition unavailable: %s", message)
        return handles

    def release(self, handles) -> None:
        if not handles:
            return
        session_bus = handles.get("session_bus")
        cookie = handles.get("session_cookie")
        if session_bus is not None and cookie is not None:
            try:
                import dbus

                session = dbus.Interface(
                    session_bus.get_object(
                        "org.gnome.SessionManager", "/org/gnome/SessionManager"
                    ),
                    "org.gnome.SessionManager",
                )
                session.Uninhibit(dbus.UInt32(int(cookie)))
            except Exception as error:  # noqa: BLE001
                LOG.warning("Could not release session inhibition: %s", error)
        if session_bus is not None:
            try:
                session_bus.close()
            except Exception:
                pass
        proc = handles.get("session_proc")
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(timeout=3)
            except Exception as error:  # noqa: BLE001
                LOG.warning("Could not release session inhibition helper: %s", error)
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        fd = handles.get("logind_fd")
        if fd is not None:
            try:
                os.close(int(fd))
            except OSError:
                pass


class InhibitionManager:
    def __init__(self, client, enabled: bool = True):
        self.client = client
        self.enabled = bool(enabled)
        self.active = False
        self.handles = None
        self._active_uid = None
        self._failed_key = None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def acquire(self, uid=None) -> bool:
        if not self.enabled:
            return False
        try:
            self.handles = self.client.acquire(uid)
            self.active = True
            self._active_uid = uid
            self._failed_key = None
            return True
        except Exception as error:  # noqa: BLE001
            LOG.warning(
                "Could not inhibit idle/screensaver for game: %s; continuing profile policy",
                error,
            )
            self.active = False
            self.handles = None
            self._active_uid = None
            self._failed_key = (uid, self.enabled)
            return False

    def release(self) -> None:
        handles = self.handles
        self.handles = None
        self.active = False
        self._active_uid = None
        if handles is None:
            return
        try:
            self.client.release(handles)
        except Exception as error:  # noqa: BLE001
            LOG.warning("Could not release idle/screensaver inhibition: %s", error)

    def reconcile(self, should_inhibit: bool, uid=None) -> None:
        if not self.enabled:
            should_inhibit = False
        if should_inhibit and self.active and self._active_uid != uid and uid is not None:
            self.release()
        if should_inhibit and not self.active:
            if self._failed_key == (uid, self.enabled):
                return
            self.acquire(uid)
        elif not should_inhibit and self.active:
            self.release()
        if not should_inhibit:
            self._failed_key = None
