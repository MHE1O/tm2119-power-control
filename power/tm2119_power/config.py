"""Configuration loading and validation for the TM2119 power policy."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
import os
from pathlib import Path
import re
import tempfile

PROFILES = ("power-saver", "balanced", "performance")

DEFAULT_CONFIG_PATH = Path("/etc/tm2119-power/policy.conf")
CONFIG_ENV = "TM2119_POLICY_CONFIG"

APP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+@-]*(?:\.desktop)?$")
USB_ID_RE = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{4}$")

BOOL_KEYS = {
    "automatic_policy",
    "remember_user_profile",
    "low_battery_enabled",
    "refresh_60hz_battery",
    "brightness_cap_enabled",
    "usb_autosuspend_enabled",
    "xray_timer_enabled",
    "idle_inhibition_enabled",
    "amdgpu_dpm_enabled",
    "game_disable_fractional_scaling",
}
INT_KEYS = {
    "low_battery_threshold": (0, 100),
    "brightness_cap_percent": (1, 100),
    "xray_timer_battery_interval": (1, 3600),
    "activity_grace_seconds": (0, 60),
    "ec_poll_interval_seconds": (1, 60),
}
PROFILE_KEYS = {"ac_profile", "battery_profile"}
LIST_KEYS = {
    "performance_apps",
    "usb_autosuspend_devices",
    "usb_autosuspend_exclusions",
}
KNOWN_KEYS = BOOL_KEYS | set(INT_KEYS) | PROFILE_KEYS | LIST_KEYS


class PolicyConfigError(ValueError):
    """Raised when policy configuration is malformed or out of range."""


_TRUE = {"true", "yes", "1", "on"}
_FALSE = {"false", "no", "0", "off"}


def _parse_bool_text(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise PolicyConfigError(f"invalid boolean value: {value!r}")


def _normalize_list(key: str, value) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise PolicyConfigError(f"{key} must be a list of strings")
    normalized = []
    for item in value:
        if not isinstance(item, str):
            raise PolicyConfigError(f"{key} entries must be strings")
        item = item.strip()
        if not item:
            raise PolicyConfigError(f"{key} entries must not be empty")
        if key == "performance_apps":
            if not APP_ID_RE.match(item) or "/" in item:
                raise PolicyConfigError(f"invalid desktop application ID: {item!r}")
        else:
            if not USB_ID_RE.match(item):
                raise PolicyConfigError(f"invalid USB vendor:product ID: {item!r}")
            item = item.lower()
        if item not in normalized:
            normalized.append(item)
    return tuple(normalized)


def validate_policy_values(data, *, partial: bool = False) -> dict:
    """Validate and normalize a policy mapping.

    ``partial=True`` accepts a subset of keys (for D-Bus ``SetPolicy``);
    otherwise all keys must be supplied.
    """
    if not isinstance(data, dict):
        raise PolicyConfigError("policy must be a mapping")
    unknown = sorted(set(data) - KNOWN_KEYS)
    if unknown:
        raise PolicyConfigError(f"unknown policy key: {unknown[0]}")
    if not partial:
        missing = sorted(KNOWN_KEYS - set(data))
        if missing:
            raise PolicyConfigError(f"missing policy key: {missing[0]}")
    normalized = {}
    for key, value in data.items():
        if key in BOOL_KEYS:
            if not isinstance(value, bool):
                raise PolicyConfigError(f"{key} must be a boolean")
            normalized[key] = value
        elif key in INT_KEYS:
            if isinstance(value, bool) or not isinstance(value, int):
                raise PolicyConfigError(f"{key} must be an integer")
            low, high = INT_KEYS[key]
            if not low <= value <= high:
                raise PolicyConfigError(f"{key} must be between {low} and {high}")
            normalized[key] = value
        elif key in PROFILE_KEYS:
            if not isinstance(value, str) or value not in PROFILES:
                raise PolicyConfigError(
                    f"{key} must be one of {', '.join(PROFILES)}"
                )
            normalized[key] = value
        elif key in LIST_KEYS:
            normalized[key] = _normalize_list(key, value)
    return normalized


@dataclass(frozen=True)
class PolicyConfig:
    automatic_policy: bool = True
    ac_profile: str = "balanced"
    battery_profile: str = "power-saver"
    remember_user_profile: bool = False
    performance_apps: tuple[str, ...] = ()
    low_battery_enabled: bool = True
    low_battery_threshold: int = 20
    refresh_60hz_battery: bool = False
    brightness_cap_enabled: bool = False
    brightness_cap_percent: int = 80
    usb_autosuspend_enabled: bool = True
    usb_autosuspend_devices: tuple[str, ...] = ("046d:c52f", "05e3:0749")
    usb_autosuspend_exclusions: tuple[str, ...] = ()
    xray_timer_enabled: bool = True
    xray_timer_battery_interval: int = 30
    idle_inhibition_enabled: bool = True
    amdgpu_dpm_enabled: bool = False
    game_disable_fractional_scaling: bool = False
    activity_grace_seconds: int = 3
    ec_poll_interval_seconds: int = 2

    def to_dict(self) -> dict:
        result = asdict(self)
        for key in LIST_KEYS:
            result[key] = list(result[key])
        return result

    def updated(self, changes: dict) -> "PolicyConfig":
        normalized = validate_policy_values(changes, partial=True)
        return replace(self, **normalized)

    @classmethod
    def from_dict(cls, data: dict) -> "PolicyConfig":
        normalized = validate_policy_values(data, partial=False)
        return cls(**normalized)


def config_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    return Path(os.environ.get(CONFIG_ENV, DEFAULT_CONFIG_PATH))


def parse_policy_text(text: str) -> PolicyConfig:
    values: dict = {}
    for line_number, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if "=" not in line:
            raise PolicyConfigError(
                f"line {line_number}: expected key = value, got {raw_line!r}"
            )
        key, raw_value = line.split("=", 1)
        key = key.strip()
        raw_value = raw_value.strip()
        if key not in KNOWN_KEYS:
            raise PolicyConfigError(f"line {line_number}: unknown policy key: {key}")
        if key in values:
            raise PolicyConfigError(f"line {line_number}: duplicate policy key: {key}")
        try:
            if key in BOOL_KEYS:
                values[key] = _parse_bool_text(raw_value)
            elif key in INT_KEYS:
                try:
                    values[key] = int(raw_value, 10)
                except ValueError as error:
                    raise PolicyConfigError(
                        f"line {line_number}: {key} must be an integer"
                    ) from error
            elif key in PROFILE_KEYS:
                values[key] = raw_value.strip("'\"")
            else:
                items = []
                for part in raw_value.split(","):
                    part = part.strip().strip("'\"")
                    if part:
                        items.append(part)
                values[key] = items
        except PolicyConfigError as error:
            if str(error).startswith("line "):
                raise
            raise PolicyConfigError(f"line {line_number}: {error}") from error
    normalized = validate_policy_values(values, partial=True)
    defaults = PolicyConfig().to_dict()
    defaults.update(normalized)
    return PolicyConfig.from_dict(defaults)


def load_policy_config(path=None) -> PolicyConfig:
    target = config_path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return PolicyConfig()
    except OSError as error:
        raise PolicyConfigError(f"cannot read policy config {target}: {error}") from error
    try:
        return parse_policy_text(text)
    except PolicyConfigError as error:
        raise PolicyConfigError(f"{target}: {error}") from error


def render_policy_text(config: PolicyConfig) -> str:
    lines = [
        "# TM2119 automatic power policy",
        "# Managed by tm2119-power-profile; edits via D-Bus/extension are persisted here.",
    ]
    values = config.to_dict()
    for field in fields(PolicyConfig):
        value = values[field.name]
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            rendered = ", ".join(value)
        else:
            rendered = str(value)
        lines.append(f"{field.name} = {rendered}")
    return "\n".join(lines) + "\n"


def save_policy_config(config: PolicyConfig, path=None) -> None:
    target = config_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(render_policy_text(config))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
