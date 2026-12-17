"""Fakeable PPD and UPower D-Bus adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging

LOG = logging.getLogger("tm2119-power")

PPD_DEST = "org.freedesktop.UPower.PowerProfiles"
PPD_PATH = "/org/freedesktop/UPower/PowerProfiles"
PPD_INTERFACE = "org.freedesktop.UPower.PowerProfiles"
APPLICATION_ID = "tm2119-power-profile"

UPOWER_DEST = "org.freedesktop.UPower"
UPOWER_PATH = "/org/freedesktop/UPower"
UPOWER_DEVICE_INTERFACE = "org.freedesktop.UPower.Device"
DISPLAY_DEVICE_PATH = "/org/freedesktop/UPower/devices/DisplayDevice"

_PROFILES = ("power-saver", "balanced", "performance")
_DEVICE_STATES = {
    1: "charging",
    2: "discharging",
    3: "empty",
    4: "fully-charged",
    5: "pending-charge",
    6: "pending-discharge",
}


def unwrap_dbus(value):
    """Recursively convert dbus-python values to plain Python objects."""
    if isinstance(value, dict):
        return {str(key): unwrap_dbus(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [unwrap_dbus(item) for item in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, (str, bytes)):
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return str(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    return value


def parse_profile(value) -> str | None:
    value = unwrap_dbus(value)
    if isinstance(value, str) and value in _PROFILES:
        return value
    return None


def parse_holds(value) -> tuple[dict, ...]:
    value = unwrap_dbus(value)
    if not isinstance(value, (list, tuple)):
        return ()
    holds = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        profile = parse_profile(entry.get("Profile", entry.get("profile")))
        if profile not in ("performance", "power-saver"):
            continue
        holds.append({
            "application_id": str(entry.get("ApplicationId", entry.get("application_id", ""))),
            "profile": profile,
            "reason": str(entry.get("Reason", entry.get("reason", ""))),
        })
    return tuple(holds)


def parse_actions_info(value) -> tuple[dict, ...]:
    value = unwrap_dbus(value)
    if not isinstance(value, (list, tuple)):
        return ()
    actions = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        name = entry.get("Name", entry.get("name"))
        if not name:
            continue
        actions.append({
            "name": str(name),
            "description": str(entry.get("Description", entry.get("description", ""))),
            "enabled": bool(entry.get("Enabled", entry.get("enabled", False))),
        })
    return tuple(actions)


def parse_actions(value) -> tuple[str, ...]:
    value = unwrap_dbus(value)
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value)


@dataclass
class PPDState:
    active_profile: str | None = None
    holds: tuple[dict, ...] = ()
    actions_info: tuple[dict, ...] = ()
    actions: tuple[str, ...] = ()

    def own_holds(self) -> tuple[dict, ...]:
        return tuple(
            hold for hold in self.holds if hold["application_id"] == APPLICATION_ID
        )

    def external_holds(self) -> tuple[dict, ...]:
        return tuple(
            hold for hold in self.holds if hold["application_id"] != APPLICATION_ID
        )


def parse_ppd_properties(properties: dict) -> PPDState:
    properties = properties or {}
    return PPDState(
        active_profile=parse_profile(properties.get("ActiveProfile")),
        holds=parse_holds(properties.get("ActiveProfileHolds", ())),
        actions_info=parse_actions_info(properties.get("ActionsInfo", ())),
        actions=parse_actions(properties.get("Actions", ())),
    )


class PPDClient:
    """High-level PPD operations with PPD's no-op semantics modelled."""

    def __init__(self, raw):
        self.raw = raw
        self.state = PPDState()
        self._own_cookie = None
        self._callback = None

    def set_callback(self, callback) -> None:
        self._callback = callback

    @property
    def active_profile(self) -> str | None:
        return self.state.active_profile

    @property
    def active_profile_holds(self) -> tuple[dict, ...]:
        return self.state.holds

    @property
    def actions_info(self) -> tuple[dict, ...]:
        return self.state.actions_info

    def refresh(self) -> PPDState:
        properties = self.raw.get_all(PPD_INTERFACE)
        self.state = parse_ppd_properties(properties)
        return self.state

    def on_properties_changed(self, changed: dict, invalidated=()) -> PPDState:
        changed = unwrap_dbus(changed or {})
        if not changed and invalidated:
            self.refresh()
        else:
            active = self.state.active_profile
            holds = self.state.holds
            actions_info = self.state.actions_info
            actions = self.state.actions
            if "ActiveProfile" in changed:
                active = parse_profile(changed["ActiveProfile"])
            if "ActiveProfileHolds" in changed:
                holds = parse_holds(changed["ActiveProfileHolds"])
            if "ActionsInfo" in changed:
                actions_info = parse_actions_info(changed["ActionsInfo"])
            if "Actions" in changed:
                actions = parse_actions(changed["Actions"])
            self.state = PPDState(active, holds, actions_info, actions)
        own = self.state.own_holds()
        if not own:
            self._own_cookie = None
        if self._callback is not None:
            self._callback(self)
        return self.state

    def apply_properties_changed(
        self, interface: str, changed: dict, invalidated=()
    ) -> PPDState:
        if interface not in ("", PPD_INTERFACE):
            return self.state
        return self.on_properties_changed(changed, invalidated)

    def own_holds(self) -> tuple[dict, ...]:
        return self.state.own_holds()

    def external_holds(self) -> tuple[dict, ...]:
        return self.state.external_holds()

    def own_hold_present(self) -> bool:
        return bool(self.own_holds())

    def set_active_profile(self, profile: str) -> bool:
        if profile not in _PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        if profile == self.state.active_profile:
            # PPD returns early without releasing holds or emitting a signal.
            return False
        self.raw.set_property(PPD_INTERFACE, "ActiveProfile", profile)
        # PPD releases all holds when a different ActiveProfile is written.
        self.state = PPDState(
            active_profile=profile,
            holds=(),
            actions_info=self.state.actions_info,
            actions=self.state.actions,
        )
        self._own_cookie = None
        return True

    def write_active_profile_property(self, profile: str) -> None:
        """Unconditional Properties.Set used in adapter tests and recovery."""
        if profile not in _PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        self.raw.set_property(PPD_INTERFACE, "ActiveProfile", profile)

    def hold_profile(
        self,
        profile: str = "performance",
        reason: str = "Steam game active",
        application_id: str = APPLICATION_ID,
    ) -> int:
        if profile not in ("performance", "power-saver"):
            raise ValueError(f"PPD cannot hold profile: {profile}")
        cookie = int(self.raw.call_method(
            PPD_INTERFACE, "HoldProfile", profile, reason, application_id
        ))
        if application_id == APPLICATION_ID:
            self._own_cookie = cookie
        holds = list(self.state.holds)
        holds.append({
            "application_id": application_id,
            "profile": profile,
            "reason": reason,
        })
        profiles = {hold["profile"] for hold in holds}
        if "power-saver" in profiles:
            effective = "power-saver"
        elif "performance" in profiles:
            effective = "performance"
        else:
            effective = self.state.active_profile
        self.state = PPDState(
            active_profile=effective,
            holds=tuple(holds),
            actions_info=self.state.actions_info,
            actions=self.state.actions,
        )
        return cookie

    def release_profile(self, cookie: int | None = None) -> bool:
        if cookie is None:
            cookie = self._own_cookie
        if cookie is None:
            return False
        self.raw.call_method(PPD_INTERFACE, "ReleaseProfile", int(cookie))
        own = [hold for hold in self.state.holds if hold["application_id"] != APPLICATION_ID]
        self.state = PPDState(
            active_profile=self.state.active_profile,
            holds=tuple(own),
            actions_info=self.state.actions_info,
            actions=self.state.actions,
        )
        self._own_cookie = None
        # PPD restores its selected base profile after the last hold releases;
        # read it back when the client supports it. If that refresh fails,
        # leave active_profile unknown so stale state cannot skip writes or
        # masquerade as a manual profile change.
        try:
            self.refresh()
        except Exception as error:  # noqa: BLE001
            LOG.warning(
                "Could not refresh PPD state after releasing hold: %s", error
            )
            self.state = PPDState(
                active_profile=None,
                holds=tuple(own),
                actions_info=self.state.actions_info,
                actions=self.state.actions,
            )
        return True

    def clear_own_hold_tracking(self) -> None:
        self._own_cookie = None

    def clear_cached_state(self) -> None:
        self.state = PPDState()
        self._own_cookie = None

    @property
    def own_cookie(self):
        return self._own_cookie

    def action_enabled(self, action: str) -> bool | None:
        for entry in self.state.actions_info:
            if entry["name"] == action:
                return entry["enabled"]
        return None

    def set_action_enabled(self, action: str, enabled: bool) -> None:
        self.raw.call_method(PPD_INTERFACE, "SetActionEnabled", action, bool(enabled))
        updated = []
        for entry in self.state.actions_info:
            if entry["name"] == action:
                updated.append({**entry, "enabled": bool(enabled)})
            else:
                updated.append(entry)
        self.state = PPDState(
            active_profile=self.state.active_profile,
            holds=self.state.holds,
            actions_info=tuple(updated),
            actions=self.state.actions,
        )


class PPDBus:
    """Raw dbus-python implementation for the PPD system-bus object."""

    def __init__(self, bus=None):
        import dbus

        self._dbus = dbus
        self.bus = bus or dbus.SystemBus()

    def _interfaces(self):
        # dbus-python proxies can stay pinned to a vanished unique name after
        # a PPD restart/package update; re-resolve the well-known name per call.
        obj = self.bus.get_object(PPD_DEST, PPD_PATH)
        properties = self._dbus.Interface(
            obj, "org.freedesktop.DBus.Properties"
        )
        interface = self._dbus.Interface(obj, PPD_INTERFACE)
        return obj, properties, interface

    def get_all(self, interface: str) -> dict:
        _obj, properties, _interface = self._interfaces()
        return unwrap_dbus(properties.GetAll(interface))

    def set_property(self, interface: str, name: str, value) -> None:
        _obj, properties, _interface = self._interfaces()
        if isinstance(value, bool):
            variant = self._dbus.Boolean(value, variant_level=1)
        elif isinstance(value, int):
            variant = self._dbus.Int64(value, variant_level=1)
        else:
            variant = self._dbus.String(str(value), variant_level=1)
        properties.Set(interface, name, variant)

    def call_method(self, interface: str, method: str, *args):
        obj, _properties, ppd_interface = self._interfaces()
        if interface != PPD_INTERFACE:
            target = self._dbus.Interface(obj, interface)
        else:
            target = ppd_interface
        converted = []
        for arg in args:
            if isinstance(arg, bool):
                converted.append(self._dbus.Boolean(arg))
            elif isinstance(arg, int):
                converted.append(self._dbus.UInt32(arg))
            else:
                converted.append(arg)
        result = getattr(target, method)(*converted)
        return unwrap_dbus(result) if not isinstance(result, int) else int(result)


@dataclass
class PowerState:
    on_ac: bool = False
    percentage: float | None = None
    battery_state: str = "unknown"
    line_power_online: tuple[bool, ...] = ()
    line_power_paths: tuple[str, ...] = ()
    display_online: bool = False

    @property
    def power_source(self) -> str:
        return "ac" if self.on_ac else "battery"


class UPowerClient:
    """UPower line-power enumeration and DisplayDevice battery state."""

    def __init__(self, raw):
        self.raw = raw
        self.line_power_paths: list[str] = []
        self.line_power_online: dict[str, bool] = {}
        self.display_properties: dict = {}
        self.state = PowerState()
        self._callback = None

    def set_callback(self, callback) -> None:
        self._callback = callback

    @staticmethod
    def _derive(
        line_paths,
        line_online: dict[str, bool],
        display: dict,
    ) -> PowerState:
        online_values = tuple(bool(line_online.get(path, False)) for path in line_paths)
        if line_paths:
            on_ac = any(online_values)
        else:
            on_ac = bool(display.get("Online", False))
        raw_percentage = display.get("Percentage")
        try:
            percentage = float(raw_percentage) if raw_percentage is not None else None
        except (TypeError, ValueError):
            percentage = None
        raw_state = display.get("State", 0)
        try:
            state_number = int(raw_state)
        except (TypeError, ValueError):
            state_number = 0
        battery_state = _DEVICE_STATES.get(state_number, "unknown")
        return PowerState(
            on_ac=on_ac,
            percentage=percentage,
            battery_state=battery_state,
            line_power_online=online_values,
            line_power_paths=tuple(line_paths),
            display_online=bool(display.get("Online", False)),
        )

    def refresh(self) -> PowerState:
        devices = unwrap_dbus(self.raw.enumerate_devices()) or []
        line_paths = []
        line_online = {}
        for path in devices:
            path = str(path)
            properties = unwrap_dbus(self.raw.get_all(path, UPOWER_DEVICE_INTERFACE))
            try:
                device_type = int(properties.get("Type", -1))
            except (TypeError, ValueError):
                device_type = -1
            if device_type == 1:
                line_paths.append(path)
                line_online[path] = bool(properties.get("Online", False))
        display = unwrap_dbus(
            self.raw.get_all(DISPLAY_DEVICE_PATH, UPOWER_DEVICE_INTERFACE)
        )
        self.line_power_paths = line_paths
        self.line_power_online = line_online
        self.display_properties = display
        self.state = self._derive(line_paths, line_online, display)
        return self.state

    def on_properties_changed(self, path: str, interface: str, changed: dict, invalidated=()) -> PowerState:
        if interface not in ("", UPOWER_DEVICE_INTERFACE):
            return self.state
        changed = unwrap_dbus(changed or {})
        if not changed and invalidated:
            # Refresh that device through the raw client.
            try:
                properties = unwrap_dbus(
                    self.raw.get_all(path, UPOWER_DEVICE_INTERFACE)
                )
                changed = properties
            except Exception:
                return self.state
        if path in self.line_power_paths:
            if "Online" in changed:
                self.line_power_online[path] = bool(changed["Online"])
        elif path == DISPLAY_DEVICE_PATH:
            self.display_properties.update(changed)
        else:
            return self.state
        self.state = self._derive(
            self.line_power_paths, self.line_power_online, self.display_properties
        )
        if self._callback is not None:
            self._callback(self)
        return self.state


class UPowerBus:
    """Raw dbus-python implementation for UPower."""

    def __init__(self, bus=None):
        import dbus

        self._dbus = dbus
        self.bus = bus or dbus.SystemBus()

    def enumerate_devices(self):
        upower = self._dbus.Interface(
            self.bus.get_object(UPOWER_DEST, UPOWER_PATH),
            "org.freedesktop.UPower",
        )
        return [str(path) for path in upower.EnumerateDevices()]

    def get_all(self, path: str, interface: str = UPOWER_DEVICE_INTERFACE) -> dict:
        obj = self.bus.get_object(UPOWER_DEST, path)
        properties = self._dbus.Interface(
            obj, "org.freedesktop.DBus.Properties"
        )
        return unwrap_dbus(properties.GetAll(interface))
