"""System D-Bus policy API (org.tm2119.PowerPolicy)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import pwd

from .config import PROFILES, PolicyConfigError
from .desktop import preferred_desktop_username

LOG = logging.getLogger("tm2119-power")

BUS_NAME = "org.tm2119.PowerPolicy"
OBJECT_PATH = "/org/tm2119/PowerPolicy"
INTERFACE = "org.tm2119.PowerPolicy"
POLKIT_ACTION = "org.tm2119.power-policy.modify"


class AuthorizationError(PermissionError):
    pass


class PolicyValidationError(ValueError):
    pass


class Authorizer:
    """Authorize policy changes via polkit for the installer's desktop user."""

    def __init__(self, desktop_user=None, polkit_checker=None):
        self.desktop_user = desktop_user or preferred_desktop_username()
        self.polkit_checker = polkit_checker

    def _desktop_uid(self):
        if not self.desktop_user:
            return None
        try:
            return pwd.getpwnam(self.desktop_user).pw_uid
        except KeyError:
            return None

    def _check_polkit(self, pid: int, start_time: int) -> bool:
        if self.polkit_checker is not None:
            return bool(self.polkit_checker(pid, start_time))
        try:
            import dbus

            bus = dbus.SystemBus()
            authority = dbus.Interface(
                bus.get_object(
                    "org.freedesktop.PolicyKit1",
                    "/org/freedesktop/PolicyKit1/Authority",
                ),
                "org.freedesktop.PolicyKit1.Authority",
            )
            subject = dbus.Struct(
                (
                    dbus.String("unix-process"),
                    dbus.Dictionary(
                        {
                            "pid": dbus.UInt32(int(pid)),
                            "start-time": dbus.UInt64(int(start_time)),
                        },
                        signature="sv",
                    ),
                ),
                signature="(sa{sv})",
            )
            result = authority.CheckAuthorization(
                subject,
                dbus.String(POLKIT_ACTION),
                dbus.Dictionary({}, signature="ss"),
                dbus.UInt32(0),
                dbus.String(""),
            )
            return bool(result[0])
        except Exception as error:  # noqa: BLE001 - fail closed
            LOG.warning("Polkit authorization check failed: %s", error)
            return False

    def authorize(self, caller: dict | None) -> None:
        if caller is None:
            raise AuthorizationError("caller identity unavailable")
        uid = caller.get("uid")
        if uid == 0:
            return
        desktop_uid = self._desktop_uid()
        if desktop_uid is None or uid != desktop_uid:
            raise AuthorizationError("caller is not authorized to modify power policy")
        pid = caller.get("pid")
        start_time = caller.get("start_time", 0)
        if pid is None:
            raise AuthorizationError("caller process identity unavailable")
        if not self._check_polkit(int(pid), int(start_time)):
            raise AuthorizationError("polkit denied power policy modification")


class PolicyService:
    def __init__(self, core, authorizer=None):
        self.core = core
        self.authorizer = authorizer or Authorizer()

    def get_policy(self) -> dict:
        return self.core.get_policy_dict()

    def get_policy_json(self) -> str:
        return json.dumps(self.get_policy(), sort_keys=True)

    def get_status(self) -> dict:
        return self.core.get_status_snapshot()

    def get_status_json(self) -> str:
        return json.dumps(self.get_status(), sort_keys=True, default=str)

    def set_policy(self, payload, caller: dict | None = None) -> dict:
        self.authorizer.authorize(caller)
        if isinstance(payload, str):
            try:
                data = json.loads(payload)
            except json.JSONDecodeError as error:
                raise PolicyValidationError(f"invalid policy JSON: {error}") from error
        else:
            data = payload
        if not isinstance(data, dict):
            raise PolicyValidationError("policy must be a JSON object")
        try:
            config = self.core.update_policy(data)
        except PolicyConfigError as error:
            raise PolicyValidationError(str(error)) from error
        return config.to_dict()

    def set_policy_json(self, payload_json: str, caller: dict | None = None) -> str:
        return json.dumps(
            self.set_policy(payload_json, caller=caller), sort_keys=True
        )

    def select_profile(self, profile: str, caller: dict | None = None) -> bool:
        self.authorizer.authorize(caller)
        if profile not in PROFILES:
            raise PolicyValidationError(f"unsupported power profile: {profile}")
        self.core.select_profile(profile, "cli")
        return True


def _proc_start_time(pid: int) -> int:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        end = raw.rfind(")")
        fields = raw[end + 2:].split()
        # Field 22 (starttime) is index 19 after the comm field.
        return int(fields[19])
    except (OSError, IndexError, ValueError):
        return 0


try:
    import dbus
    import dbus.service

    class PolicyDBusObject(dbus.service.Object):
        def __init__(self, bus, path, core, authorizer=None):
            super().__init__(bus, path)
            self.bus = bus
            self.service = PolicyService(core, authorizer)
            self._bus_daemon = dbus.Interface(
                bus.get_object(
                    "org.freedesktop.DBus", "/org/freedesktop/DBus"
                ),
                "org.freedesktop.DBus",
            )

        def _caller_from_sender(self, sender: str | None) -> dict | None:
            if not sender:
                return None
            try:
                uid = int(self._bus_daemon.GetConnectionUnixUser(sender))
                pid = int(self._bus_daemon.GetConnectionUnixProcessID(sender))
                return {"uid": uid, "pid": pid, "start_time": _proc_start_time(pid)}
            except Exception:  # noqa: BLE001
                return None

        @staticmethod
        def _error(name: str, message: str):
            raise dbus.exceptions.DBusException(message, name=name)

        @dbus.service.method(INTERFACE, in_signature="", out_signature="s")
        def GetPolicy(self) -> str:  # noqa: N802
            return self.service.get_policy_json()

        @dbus.service.method(INTERFACE, in_signature="s", out_signature="s", sender_keyword="sender")
        def SetPolicy(self, payload: str, sender=None) -> str:  # noqa: N802
            caller = self._caller_from_sender(sender)
            try:
                return self.service.set_policy_json(payload, caller=caller)
            except AuthorizationError as error:
                self._error(f"{INTERFACE}.AuthorizationDenied", str(error))
            except PolicyValidationError as error:
                self._error(f"{INTERFACE}.InvalidPolicy", str(error))
            except Exception as error:  # noqa: BLE001
                self._error(f"{INTERFACE}.Error", str(error))

        @dbus.service.method(INTERFACE, in_signature="", out_signature="s")
        def GetStatus(self) -> str:  # noqa: N802
            return self.service.get_status_json()

        @dbus.service.method(INTERFACE, in_signature="s", out_signature="b", sender_keyword="sender")
        def SelectProfile(self, profile: str, sender=None) -> bool:  # noqa: N802
            caller = self._caller_from_sender(sender)
            try:
                return self.service.select_profile(profile, caller=caller)
            except AuthorizationError as error:
                self._error(f"{INTERFACE}.AuthorizationDenied", str(error))
            except PolicyValidationError as error:
                self._error(f"{INTERFACE}.InvalidProfile", str(error))
            except Exception as error:  # noqa: BLE001
                self._error(f"{INTERFACE}.Error", str(error))

except ImportError:  # pragma: no cover - dbus-python optional for tests
    PolicyDBusObject = None  # type: ignore[assignment]
