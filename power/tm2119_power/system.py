"""Linux system adapter for TM2119 power-profile control."""

from __future__ import annotations

import glob
import logging
import os
from pathlib import Path
import pwd
import re
import subprocess
import time

from . import PROFILE_TO_STNM, PROFILES


LOG = logging.getLogger("tm2119-power")
ACPI_CALL = Path("/proc/acpi/call")
ACPI_TABLE = Path("/sys/kernel/config/acpi/table/tm2119")
DEFAULT_AML = Path("/usr/local/share/tm2119/tm2119-runtime.aml")
CPUFREQ_POLICIES = "/sys/devices/system/cpu/cpufreq/policy*"
PPD_DEST = "org.freedesktop.UPower.PowerProfiles"
PPD_PATH = "/org/freedesktop/UPower/PowerProfiles"
PPD_INTERFACE = "org.freedesktop.UPower.PowerProfiles"
# The firmware's _Q24 waits ~500 ms before updating STNM after Fn+K. Poll
# for the change (bounded) instead of trusting a fixed sleep, so a late
# firmware transition is not mistaken for "same profile again".
HOTKEY_STNM_TIMEOUT_SECONDS = 2.0
HOTKEY_STNM_POLL_INTERVAL_SECONDS = 0.05

PROFILE_INFO = {
    "power-saver": (
        "Power Saver (Eco)",
        "20 W sustained · 35 W fast",
        "power-profile-power-saver-symbolic",
        ("power", "balance_power", "default"),
    ),
    "balanced": (
        "Balanced",
        "48 W sustained · 60 W fast",
        "power-profile-balanced-symbolic",
        ("balance_performance", "balance_power", "default", "performance"),
    ),
    "performance": (
        "Performance (Turbo)",
        "54 W sustained · 65 W fast",
        "power-profile-performance-symbolic",
        ("performance",),
    ),
}


class SystemBackend:
    def __init__(self, aml_path: Path | None = None):
        self.aml_path = aml_path or Path(os.environ.get("TM2119_AML", DEFAULT_AML))
        self._acpi_ready = False

    def acpi(self, expression: str) -> str:
        """Execute a known, fixed ACPI expression through acpi_call."""
        with ACPI_CALL.open("w", encoding="ascii") as stream:
            stream.write(expression)
        raw = ACPI_CALL.read_bytes().replace(b"\0", b"").decode("utf-8", "replace").strip()
        if "Error" in raw or raw.startswith("AE_"):
            raise RuntimeError(f"ACPI call {expression!r} failed: {raw}")
        return raw

    @staticmethod
    def _acpi_integer(raw: str) -> int:
        match = re.search(r"0x[0-9a-fA-F]+|\b\d+\b", raw)
        if not match:
            raise RuntimeError(f"ACPI returned no integer: {raw!r}")
        return int(match.group(0), 0)

    def ensure_acpi(self) -> None:
        if self._acpi_ready:
            return
        if not self.aml_path.is_file():
            raise RuntimeError(f"runtime SSDT not found: {self.aml_path}")
        subprocess.run(["modprobe", "acpi_configfs"], check=True)
        if not ACPI_CALL.exists():
            subprocess.run(["modprobe", "acpi_call"], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not ACPI_CALL.exists():
            raise RuntimeError(
                "acpi_call module is unavailable (/proc/acpi/call is missing); "
                "start tm2119-power-profile.service or run "
                "/usr/local/bin/tm2119-acpi-provision and check the service journal"
            )
        if not ACPI_TABLE.exists():
            ACPI_TABLE.mkdir(parents=True)
            (ACPI_TABLE / "aml").write_bytes(self.aml_path.read_bytes())
        # Resolve all methods before considering the table ready.
        self.acpi(r"\GPTI")
        self._acpi_ready = True

    def get_stnm(self) -> int:
        self.ensure_acpi()
        return self._acpi_integer(self.acpi(r"\GETM"))

    def wait_for_stnm_change(
        self,
        last_stnm: int,
        timeout: float = HOTKEY_STNM_TIMEOUT_SECONDS,
        interval: float = HOTKEY_STNM_POLL_INTERVAL_SECONDS,
    ) -> int | None:
        """Poll STNM until it differs from ``last_stnm`` (bounded wait).

        Returns the new STNM value, or None if it never changed within
        ``timeout`` — callers must then skip handling the hotkey entirely
        (no re-apply, no OSD) instead of re-announcing the current profile.
        """
        deadline = time.monotonic() + timeout
        while True:
            stnm = self.get_stnm()
            if stnm != last_stnm:
                return stnm
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(interval, remaining))

    def get_dptc(self) -> int:
        self.ensure_acpi()
        return self._acpi_integer(self.acpi(r"\ADPT"))

    def get_gnome_profile(self) -> str:
        result = subprocess.run(
            [
                "gdbus", "call", "--system", "--dest", PPD_DEST,
                "--object-path", PPD_PATH, "--method",
                "org.freedesktop.DBus.Properties.Get", PPD_INTERFACE, "ActiveProfile",
            ],
            check=True, capture_output=True, text=True, timeout=5,
        )
        match = re.search(r"<['\"]([a-z-]+)['\"]>", result.stdout)
        if not match or match.group(1) not in PROFILES:
            raise RuntimeError(f"could not read GNOME ActiveProfile: {result.stdout.strip()}")
        return match.group(1)

    def set_gnome_profile(self, profile: str) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        # powerprofilesctl is the supported command-line client for PPD's D-Bus API.
        subprocess.run(["powerprofilesctl", "set", profile], check=True, timeout=8)

    @staticmethod
    def _is_service_absent_error(error: Exception) -> bool:
        names = []
        name_getter = getattr(error, "get_dbus_name", None)
        if callable(name_getter):
            try:
                names.append(name_getter())
            except Exception:  # noqa: BLE001
                pass
        dbus_name = getattr(error, "dbus_name", None)
        if dbus_name:
            names.append(dbus_name)
        absent_names = (
            "org.freedesktop.DBus.Error.ServiceUnknown",
            "org.freedesktop.DBus.Error.NameHasNoOwner",
        )
        if any(name in absent_names for name in names if name):
            return True
        text = str(error)
        return any(name in text for name in absent_names)

    def select_profile(self, profile: str) -> str:
        """Record a manual selection through the daemon, else fall back to PPD."""
        if profile not in PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        try:
            import dbus
        except ImportError:
            self.set_gnome_profile(profile)
            return "ppd"

        bus = dbus.SystemBus()
        try:
            has_daemon = bus.name_has_owner("org.tm2119.PowerPolicy")
        except Exception as error:  # noqa: BLE001
            if self._is_service_absent_error(error):
                has_daemon = False
            else:
                raise
        if not has_daemon:
            self.set_gnome_profile(profile)
            return "ppd"

        try:
            remote = bus.get_object(
                "org.tm2119.PowerPolicy", "/org/tm2119/PowerPolicy"
            )
            interface = dbus.Interface(remote, "org.tm2119.PowerPolicy")
            interface.SelectProfile(profile)
        except Exception as error:  # noqa: BLE001
            if self._is_service_absent_error(error):
                LOG.debug(
                    "Daemon disappeared during selection (%s); falling back to PPD",
                    error,
                )
                self.set_gnome_profile(profile)
                return "ppd"
            raise
        return "daemon"

    def sync_epp(self, profile: str) -> None:
        candidates = PROFILE_INFO[profile][3]
        # power-profiles-daemon already owns EPP and chooses balance_power
        # instead of balance_performance while on battery.  Preserve either of
        # the profile's preferred values so this service does not undo PPD's
        # battery-aware choice on every synchronization pass.
        preferred = set(candidates[:2])
        for policy in glob.glob(CPUFREQ_POLICIES):
            policy_path = Path(policy)
            preference = policy_path / "energy_performance_preference"
            available_path = policy_path / "energy_performance_available_preferences"
            if not preference.exists() or not available_path.exists():
                continue
            current = preference.read_text().strip()
            if current in preferred:
                continue
            available = available_path.read_text().split()
            target = next((item for item in candidates if item in available), None)
            if target is None or current == target:
                continue
            try:
                preference.write_text(target)
            except OSError as error:
                LOG.warning("Cannot set EPP on %s to %s: %s", policy_path.name, target, error)

    def apply_profile(self, profile: str) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        self.ensure_acpi()
        mode = PROFILE_TO_STNM[profile]
        raw = self.acpi(rf"\APPL {mode:#x}")
        stnm = self._acpi_integer(raw)
        if stnm != mode:
            raise RuntimeError(
                f"EC profile mismatch: expected {mode:#04x}, got {stnm:#04x}"
            )
        dptc = self.get_dptc()
        if dptc != 0:
            raise RuntimeError(f"DPTC lock failed: expected 0, got {dptc}")
        self.sync_epp(profile)
        LOG.info("Applied %s (HAC1 STNM=%d, DPTC=0)", profile, mode)

    def _call_session_method(self, method: str, args: list[str]) -> None:
        command = [
            "gdbus", "call", "--session", "--dest", "org.gnome.Shell",
            "--object-path", "/org/tm2119/PowerProfile", "--method",
            f"org.tm2119.PowerProfile.{method}", *args,
        ]
        for bus in glob.glob("/run/user/[0-9]*/bus"):
            runtime_dir = str(Path(bus).parent)
            uid = int(Path(runtime_dir).name)
            if uid < 1000:
                # Skip root and system users; they do not own a GNOME Shell
                # session and would only produce noisy D-Bus failures.
                continue
            try:
                user = pwd.getpwuid(uid)
                env = {
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus}",
                    "XDG_RUNTIME_DIR": runtime_dir,
                    "HOME": user.pw_dir,
                }
                if os.geteuid() == uid:
                    child_env = os.environ.copy()
                    child_env.update(env)
                    subprocess.run(command, env=child_env, check=True, timeout=4,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                elif os.geteuid() == 0:
                    def demote():
                        os.setgroups([])
                        os.setgid(user.pw_gid)
                        os.setuid(uid)
                    subprocess.run(command, env=env, preexec_fn=demote, check=True, timeout=4,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as error:
                LOG.warning("Could not call %s for uid %d: %s", method, uid, error)

    def show_osd(self, profile: str, source: str) -> None:
        self._call_session_method("ShowProfile", [profile, source])

    def show_warning(self, title: str, body: str) -> None:
        # OSD-only notifications: the updated extension exposes ShowWarning;
        # there is intentionally no desktop-notification fallback.
        self._call_session_method("ShowWarning", [title, body])

    def daemon(self, poll_interval: float = 0.5) -> None:
        from .daemon_runtime import run_daemon

        run_daemon(self)

    def status(self) -> str:
        from .state import read_status_snapshot
        from .status import format_full_status

        lines = [f"GNOME ActiveProfile: {self.get_gnome_profile()}"]
        lines.append(f"EC STNM: {self.get_stnm():#04x}")
        lines.append(f"DPTC: {self.get_dptc():#04x}")
        preferences = []
        for policy in sorted(glob.glob(CPUFREQ_POLICIES)):
            path = Path(policy) / "energy_performance_preference"
            if path.exists():
                value = path.read_text().strip()
                if value not in preferences:
                    preferences.append(value)
        lines.append("CPU EPP: " + (", ".join(preferences) if preferences else "unavailable"))
        return format_full_status(lines, read_status_snapshot())
