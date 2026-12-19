"""GLib/D-Bus runtime wiring for the TM2119 power-policy daemon."""

from __future__ import annotations

import logging
import signal
import time

from .activity import PerfAppDetector, SteamActivityTracker, UnifiedGameScanner
from .adapters import (
    DISPLAY_DEVICE_PATH,
    PPD_DEST,
    PPD_INTERFACE,
    PPD_PATH,
    UPOWER_DEST,
    PPDBus,
    PPDClient,
    UPowerBus,
    UPowerClient,
)
from .daemon import (
    HOTKEY_STNM_POLL_INTERVAL_SECONDS,
    PowerDaemonCore,
    ReconcileCoalescer,
)
from .dbus_api import BUS_NAME, OBJECT_PATH, PolicyDBusObject
from .desktop import preferred_desktop_home
from .display_scaling import FullscreenScalingController
from .fullscreen_sensor import FullscreenSensor
from .inhibit import DbusInhibitionClient, InhibitionManager
from .side_effects import (
    BrightnessController,
    GdctlRunner,
    PpdActionController,
    RefreshController,
    SideEffectCoordinator,
    SystemdRunner,
    UsbAutosuspendController,
    XrayTimerController,
    discover_gpu_dpm_paths,
)
from .state import (
    JsonStateStore,
    conflict_state_path,
    runtime_state_path,
)

LOG = logging.getLogger("tm2119-power")


def _build_core(backend, system_bus):
    ppd = PPDClient(PPDBus(system_bus))
    upower = UPowerClient(UPowerBus(system_bus))
    runtime_store = JsonStateStore(runtime_state_path())
    conflict_store = JsonStateStore(conflict_state_path())
    side_effects = SideEffectCoordinator(
        refresh=RefreshController(GdctlRunner(), runtime_store),
        scaling=FullscreenScalingController(GdctlRunner(), runtime_store),
        brightness=BrightnessController(runtime_store),
        usb=UsbAutosuspendController(runtime_store),
        xray=XrayTimerController(SystemdRunner(), runtime_store),
        ppd_action=PpdActionController(
            ppd,
            conflict_store,
            runner=SystemdRunner("powerprofilesctl"),
            dpm_paths=discover_gpu_dpm_paths(),
        ),
    )
    inhibition = InhibitionManager(
        DbusInhibitionClient(system_bus=system_bus)
    )
    scanner = UnifiedGameScanner()
    core = PowerDaemonCore(
        ppd=ppd,
        upower=upower,
        backend=backend,
        runtime_store=runtime_store,
        conflict_store=conflict_store,
        steam_scanner=scanner,
        steam_tracker=SteamActivityTracker(scanner),
        perf_detector=PerfAppDetector(home=preferred_desktop_home()),
        inhibition=inhibition,
        side_effects=side_effects,
        fullscreen_sensor=FullscreenSensor(),
    )
    return core, side_effects


class RuntimeEventWiring:
    """Register PPD/UPower D-Bus signals in a testable unit."""

    def __init__(
        self,
        system_bus,
        core,
        request_reconcile,
        *,
        timeout_add,
        logger=LOG,
        is_shutting_down=None,
    ):
        self.system_bus = system_bus
        self.core = core
        self.request_reconcile = request_reconcile
        self.timeout_add = timeout_add
        self.logger = logger
        self.is_shutting_down = is_shutting_down or (lambda: False)
        self._upower_subscriptions = set()
        self._ppd_restart_source = None
        self._ppd_restart_attempts = 0

    def register(self):
        self._register_ppd_properties()
        self.subscribe_current_upower_paths()
        self._register_upower_owner_changes()
        self._register_ppd_owner_changes()
        return self

    def subscribe_upower(self, path):
        path = str(path) if path is not None else ""
        if not path or path in self._upower_subscriptions:
            return False
        self._upower_subscriptions.add(path)

        def handler(interface, changed, invalidated, *_args, _path=path):
            if interface not in ("", "org.freedesktop.UPower.Device"):
                return
            try:
                self.core.notify_upower_changed(_path, interface, changed, invalidated)
            except Exception as error:  # noqa: BLE001
                self.logger.warning("UPower signal handling failed: %s", error)

        self.system_bus.add_signal_receiver(
            handler,
            signal_name="PropertiesChanged",
            dbus_interface="org.freedesktop.DBus.Properties",
            path=path,
            bus_name=UPOWER_DEST,
        )
        return True

    def subscribe_current_upower_paths(self):
        self.subscribe_upower(DISPLAY_DEVICE_PATH)
        for path in getattr(self.core.upower, "line_power_paths", ()) or ():
            self.subscribe_upower(path)

    def _register_ppd_properties(self):
        def handler(interface, changed, invalidated, *_args):
            if interface not in ("", PPD_INTERFACE):
                return
            try:
                self.core.notify_ppd_changed(interface, changed, invalidated)
            except Exception as error:  # noqa: BLE001
                self.logger.warning("PPD signal handling failed: %s", error)

        self.system_bus.add_signal_receiver(
            handler,
            signal_name="PropertiesChanged",
            dbus_interface="org.freedesktop.DBus.Properties",
            path=PPD_PATH,
            bus_name=PPD_DEST,
        )

    def _register_upower_owner_changes(self):
        def upower_name_owner(name, old_owner, new_owner):
            if name != UPOWER_DEST or not new_owner:
                return
            try:
                self.core.upower.refresh()
            except Exception as error:  # noqa: BLE001
                self.logger.warning("UPower refresh after owner change failed: %s", error)
            self.subscribe_current_upower_paths()
            self.request_reconcile("upower-owner")

        self.system_bus.add_signal_receiver(
            upower_name_owner,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
            arg0=UPOWER_DEST,
        )

    def _register_ppd_owner_changes(self):
        def ppd_name_owner(name, old_owner, new_owner):
            if name != PPD_DEST:
                return
            if not new_owner:
                if old_owner:
                    self.logger.warning(
                        "Power-profiles-daemon disappeared; waiting for restart"
                    )
                    try:
                        self.core.mark_ppd_unavailable()
                    except Exception as error:  # noqa: BLE001
                        self.logger.warning(
                            "Failed to mark PPD unavailable: %s", error
                        )
                    self.request_reconcile("ppd-owner-lost")
                return
            if self._ppd_restart_source is None:
                self._ppd_restart_attempts = 0
                self._ppd_restart_source = self.timeout_add(
                    500, self._ppd_restarted
                )

        self.system_bus.add_signal_receiver(
            ppd_name_owner,
            signal_name="NameOwnerChanged",
            dbus_interface="org.freedesktop.DBus",
            arg0=PPD_DEST,
        )

    def _ppd_restarted(self):
        self._ppd_restart_source = None
        if self.is_shutting_down():
            return False
        try:
            self.core.handle_ppd_restart()
        except Exception as error:  # noqa: BLE001
            self.logger.error("PPD restart reconciliation failed: %s", error)
        if (
            not self.core.ppd_available
            and self._ppd_restart_attempts < 20
        ):
            self._ppd_restart_attempts += 1
            self._ppd_restart_source = self.timeout_add(500, self._ppd_restarted)
            return False
        self._ppd_restart_attempts = 0
        return False


def run_daemon(backend):
    try:
        import dbus
        import dbus.service
        from dbus.mainloop.glib import DBusGMainLoop
        from gi.repository import GLib
    except Exception as error:  # noqa: BLE001
        LOG.error(
            "D-Bus/GLib runtime unavailable (%s); falling back to low-frequency polling",
            error,
        )
        _run_legacy_fallback(backend)
        return

    DBusGMainLoop(set_as_default=True)
    try:
        system_bus = dbus.SystemBus()
        core, side_effects = _build_core(backend, system_bus)
    except Exception as error:  # noqa: BLE001
        LOG.error(
            "Could not initialize system D-Bus adapters (%s); falling back to low-frequency polling",
            error,
        )
        _run_legacy_fallback(backend)
        return

    loop = GLib.MainLoop()
    hotkey_state = {"source": None}
    shutting_down = {"done": False}
    acpi_listener = None
    service_object = None
    bus_name = None

    coalescer = ReconcileCoalescer(
        reconcile=lambda reason=None: core.reconcile(reason=reason),
        idle_add=lambda callback: GLib.idle_add(callback),
        logger=LOG,
    )

    def request_reconcile(reason="event"):
        if shutting_down["done"]:
            return
        coalescer.request(reason)

    core.schedule_reconcile = request_reconcile
    core._sensor_async = True

    wiring = RuntimeEventWiring(
        system_bus,
        core,
        request_reconcile,
        timeout_add=GLib.timeout_add,
        logger=LOG,
        is_shutting_down=lambda: shutting_down["done"],
    )
    # Register signal receivers and owner-change handlers before initial
    # reconciliation so events emitted during startup are not dropped.
    wiring.register()

    try:
        core.initialize()
    except Exception as error:  # noqa: BLE001
        LOG.error("Initial policy reconciliation failed: %s", error)
    # Initial reconciliation refreshes UPower and may discover line-power
    # devices that were not present when the first subscription pass ran.
    wiring.subscribe_current_upower_paths()

    def hotkey_tick():
        if shutting_down["done"]:
            hotkey_state["source"] = None
            return False
        try:
            core.check_hotkey_wait()
        except Exception as error:  # noqa: BLE001
            LOG.warning("Fn+K STNM wait failed: %s", error)
        if not core.hotkey_waiting:
            hotkey_state["source"] = None
            return False
        return True

    def start_hotkey_timer():
        if hotkey_state["source"] is None:
            hotkey_state["source"] = GLib.timeout_add(
                int(HOTKEY_STNM_POLL_INTERVAL_SECONDS * 1000), hotkey_tick
            )

    def acpi_ready(_fd, _condition):
        if acpi_listener is None or shutting_down["done"]:
            return False
        try:
            for device_class, _bus_id, kind in acpi_listener.next_events():
                if device_class != "wmi" or kind != 0x20:
                    continue
                try:
                    core.handle_wmi_notification()
                except Exception as error:  # noqa: BLE001
                    LOG.warning("WMI notification handling failed: %s", error)
                if core.hotkey_waiting:
                    start_hotkey_timer()
        except OSError as error:
            LOG.warning("ACPI event read failed: %s", error)
        return True

    from .acpi_events import AcpiEventListener

    try:
        acpi_listener = AcpiEventListener()
        GLib.io_add_watch(acpi_listener.fileno(), GLib.IO_IN, acpi_ready)
        LOG.info("Listening for Fn+K WMI event 0x16 and PPD/UPower D-Bus signals")
    except OSError as error:
        acpi_listener = None
        LOG.warning("ACPI events unavailable (%s); using EC state polling", error)

    # EC STNM fallback poll: a 1 s base timer only calls ACPI when the
    # configured poll interval (default 2 s) is due. Activity detection is
    # not event-driven, so it keeps its own 2 s cadence even when the EC
    # poll interval is set slower.
    ec_state = {"next_due": time.monotonic() + core.config.ec_poll_interval_seconds}
    activity_state = {"next_due": time.monotonic() + 2.0}

    def ec_tick():
        if shutting_down["done"]:
            return False
        now = time.monotonic()
        interval = max(1, int(core.config.ec_poll_interval_seconds))
        if now >= ec_state["next_due"]:
            try:
                core.poll_ec()
            except Exception as error:  # noqa: BLE001
                LOG.warning("EC STNM poll failed: %s", error)
            ec_state["next_due"] = now + interval
        if now >= activity_state["next_due"]:
            try:
                core.poll_activity()
            except Exception as error:  # noqa: BLE001
                LOG.warning("Activity poll failed: %s", error)
            activity_state["next_due"] = now + 2.0
        return True

    GLib.timeout_add_seconds(1, ec_tick)

    def fullscreen_tick():
        if shutting_down["done"]:
            return False
        try:
            core.poll_fullscreen()
        except Exception as error:  # noqa: BLE001
            LOG.warning("Fullscreen sensor poll failed: %s", error)
        return True

    GLib.timeout_add(500, fullscreen_tick)

    def side_effect_retry_tick():
        if shutting_down["done"]:
            return False
        pending = any(
            bool(getattr(controller, "pending", False))
            for controller in (
                side_effects.refresh,
                side_effects.scaling,
                side_effects.brightness,
                side_effects.usb,
                side_effects.xray,
                side_effects.ppd_action,
            )
        )
        if pending:
            request_reconcile("side-effect-retry")
        return True

    GLib.timeout_add_seconds(10, side_effect_retry_tick)

    try:
        bus_name = dbus.service.BusName(BUS_NAME, system_bus)
        service_object = PolicyDBusObject(system_bus, OBJECT_PATH, core)
        LOG.info("Exported %s at %s", BUS_NAME, OBJECT_PATH)
    except Exception as error:  # noqa: BLE001
        LOG.error(
            "Could not export %s (%s); policy API unavailable", BUS_NAME, error
        )

    def shutdown():
        if shutting_down["done"]:
            return
        shutting_down["done"] = True
        try:
            core.stop()
        except Exception as error:  # noqa: BLE001
            LOG.warning("Daemon stop cleanup failed: %s", error)
        if acpi_listener is not None:
            try:
                acpi_listener.close()
            except OSError:
                pass
        if service_object is not None:
            try:
                service_object.remove_from_connection()
            except Exception:
                pass
        loop.quit()

    def on_signal():
        shutdown()
        return False

    def add_unix_signal(signum, callback):
        try:
            from gi.repository import GLibUnix

            return GLibUnix.signal_add(GLib.PRIORITY_HIGH, signum, callback)
        except (ImportError, AttributeError):
            return GLib.unix_signal_add(GLib.PRIORITY_HIGH, signum, callback)

    add_unix_signal(signal.SIGTERM, on_signal)
    add_unix_signal(signal.SIGINT, on_signal)

    try:
        loop.run()
    finally:
        shutdown()


def _run_legacy_fallback(backend, poll_interval: float = 5.0):
    """Low-frequency fallback so the service still applies a profile."""
    from . import PROFILE_TO_STNM, STNM_TO_PROFILE

    LOG.warning("Running low-frequency fallback profile poll")
    last_profile = None
    last_stnm = None
    while True:
        try:
            profile = backend.get_gnome_profile()
            if profile != last_profile:
                backend.apply_profile(profile)
                last_profile = profile
            stnm = backend.get_stnm()
            if last_stnm is None:
                last_stnm = PROFILE_TO_STNM[profile]
            elif stnm != last_stnm:
                new_profile = STNM_TO_PROFILE.get(stnm)
                if new_profile:
                    backend.select_profile(new_profile)
                    last_profile = new_profile
                last_stnm = stnm
            time.sleep(poll_interval)
        except KeyboardInterrupt:
            return
        except Exception as error:  # noqa: BLE001
            LOG.error("Fallback profile synchronization failed: %s", error)
            time.sleep(max(poll_interval, 5.0))
