import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power import daemon_runtime
from tm2119_power.adapters import (
    DISPLAY_DEVICE_PATH,
    PPD_DEST,
    PPD_PATH,
    UPOWER_DEST,
    UPOWER_DEVICE_INTERFACE,
)


class FakeBus:
    def __init__(self, events=None):
        self.receivers = []
        self.events = events if events is not None else []

    def add_signal_receiver(self, handler, **kwargs):
        self.receivers.append((handler, kwargs))
        self.events.append(("register", kwargs.get("signal_name"), kwargs))

    def find(self, signal_name, **match):
        handlers = []
        for handler, kwargs in self.receivers:
            if kwargs.get("signal_name") != signal_name:
                continue
            if all(kwargs.get(key) == value for key, value in match.items()):
                handlers.append(handler)
        return handlers


class FakeUPower:
    def __init__(self, paths=(), refreshed_paths=None, error=None):
        self.line_power_paths = list(paths)
        self.refreshed_paths = (
            list(refreshed_paths) if refreshed_paths is not None else None
        )
        self.error = error
        self.refresh_calls = 0

    def refresh(self):
        self.refresh_calls += 1
        if self.error is not None:
            raise self.error
        if self.refreshed_paths is not None:
            self.line_power_paths = list(self.refreshed_paths)
        return self.line_power_paths


class FakeCore:
    def __init__(self, upower, bus=None, events=None):
        self.upower = upower
        self.ppd_available = False
        self.bus = bus
        self.events = events if events is not None else []
        self.upower_signals = []
        self.ppd_signals = []
        self.marked_unavailable = 0
        self.restarted = 0
        self.initialized = 0
        self.stopped = 0
        self.config = types.SimpleNamespace(ec_poll_interval_seconds=0.2)
        self.schedule_reconcile = None

    def notify_upower_changed(self, path, interface, changed, invalidated=()):
        self.upower_signals.append((path, interface, changed))

    def notify_ppd_changed(self, interface, changed, invalidated=()):
        self.ppd_signals.append((interface, changed))

    def mark_ppd_unavailable(self):
        self.marked_unavailable += 1
        self.ppd_available = False

    def handle_ppd_restart(self):
        self.restarted += 1

    def initialize(self):
        self.initialized += 1
        handlers = self.bus.find(
            "PropertiesChanged",
            path=DISPLAY_DEVICE_PATH,
            bus_name=UPOWER_DEST,
        )
        if handlers:
            handlers[0](UPOWER_DEVICE_INTERFACE, {"Online": True}, [])
        self.events.append(("initialize",))
        self.upower.line_power_paths = ["/line/startup"]

    def stop(self):
        self.stopped += 1

    def poll_ec(self):
        pass

    def poll_activity(self):
        pass

    def check_hotkey_wait(self):
        pass

    @property
    def hotkey_waiting(self):
        return False


class RuntimeWiringTests(unittest.TestCase):
    def _make_wiring(self, bus, core, reasons, timers=None):
        timers = timers if timers is not None else []

        def timeout_add(ms, callback):
            timers.append((ms, callback))
            return len(timers)

        return daemon_runtime.RuntimeEventWiring(
            bus,
            core,
            reasons.append,
            timeout_add=timeout_add,
        ).register()

    def _upower_paths(self, bus):
        return [
            kwargs["path"]
            for _handler, kwargs in bus.receivers
            if kwargs.get("signal_name") == "PropertiesChanged"
            and kwargs.get("bus_name") == UPOWER_DEST
        ]

    def test_register_subscribes_display_and_current_paths_idempotently(self):
        bus = FakeBus()
        upower = FakeUPower(paths=["/line/a"])
        core = FakeCore(upower)
        wiring = self._make_wiring(bus, core, [])

        upower.line_power_paths = ["/line/a", "/line/b"]
        wiring.subscribe_current_upower_paths()
        wiring.subscribe_current_upower_paths()

        paths = self._upower_paths(bus)
        self.assertEqual(paths.count(DISPLAY_DEVICE_PATH), 1)
        self.assertEqual(paths.count("/line/a"), 1)
        self.assertEqual(paths.count("/line/b"), 1)
        self.assertEqual(len(paths), 3)

    def test_upower_owner_restart_refreshes_subscribes_new_paths_and_reconciles(self):
        bus = FakeBus()
        upower = FakeUPower(
            paths=["/line/old"],
            refreshed_paths=["/line/old", "/line/new"],
        )
        core = FakeCore(upower)
        reasons = []
        self._make_wiring(bus, core, reasons)

        handler = bus.find("NameOwnerChanged", arg0=UPOWER_DEST)[0]
        handler(UPOWER_DEST, ":1.1", ":1.2")

        self.assertEqual(upower.refresh_calls, 1)
        self.assertIn("/line/new", self._upower_paths(bus))
        self.assertEqual(reasons, ["upower-owner"])

    def test_upower_owner_restart_refresh_error_still_resubscribes_and_reconciles(self):
        bus = FakeBus()
        upower = FakeUPower(paths=["/line/old"], error=RuntimeError("bus down"))
        core = FakeCore(upower)
        reasons = []
        self._make_wiring(bus, core, reasons)

        upower.line_power_paths = ["/line/old", "/line/new"]
        handler = bus.find("NameOwnerChanged", arg0=UPOWER_DEST)[0]
        handler(UPOWER_DEST, ":1.1", ":1.2")

        self.assertEqual(upower.refresh_calls, 1)
        self.assertIn("/line/new", self._upower_paths(bus))
        self.assertEqual(reasons, ["upower-owner"])

    def test_ppd_owner_loss_marks_unavailable_and_reconciles(self):
        bus = FakeBus()
        core = FakeCore(FakeUPower())
        core.ppd_available = True
        reasons = []
        timers = []
        self._make_wiring(bus, core, reasons, timers)

        handler = bus.find("NameOwnerChanged", arg0=PPD_DEST)[0]
        handler(PPD_DEST, ":1.5", "")

        self.assertEqual(core.marked_unavailable, 1)
        self.assertFalse(core.ppd_available)
        self.assertEqual(reasons, ["ppd-owner-lost"])
        self.assertEqual(timers, [])

    def test_ppd_new_owner_still_uses_restart_retry_timer(self):
        bus = FakeBus()
        core = FakeCore(FakeUPower())
        reasons = []
        timers = []
        self._make_wiring(bus, core, reasons, timers)

        handler = bus.find("NameOwnerChanged", arg0=PPD_DEST)[0]
        handler(PPD_DEST, "", ":1.6")

        self.assertEqual(len(timers), 1)
        self.assertEqual(timers[0][0], 500)
        timers[0][1]()
        self.assertEqual(core.restarted, 1)
        # Still unavailable: the retry timer reschedules.
        self.assertEqual(len(timers), 2)


class RunDaemonWiringTests(unittest.TestCase):
    def test_registers_receivers_before_initialize_and_resubscribes_after(self):
        events = []
        bus = FakeBus(events=events)
        core = FakeCore(FakeUPower(), bus=bus, events=events)
        reasons = []
        timers = []

        class FakeMainLoop:
            def run(self):
                pass

            def quit(self):
                pass

        class FakeGLib:
            PRIORITY_HIGH = 0
            IO_IN = 1

            @staticmethod
            def MainLoop():
                return FakeMainLoop()

            @staticmethod
            def idle_add(callback):
                timers.append((None, callback))
                return 1

            @staticmethod
            def timeout_add(ms, callback):
                timers.append((ms, callback))
                return len(timers)

            @staticmethod
            def timeout_add_seconds(seconds, callback):
                timers.append((seconds * 1000, callback))
                return len(timers)

            @staticmethod
            def io_add_watch(*_args):
                return 1

            @staticmethod
            def unix_signal_add(*_args):
                return 1

        fake_dbus = types.ModuleType("dbus")
        fake_service = types.ModuleType("dbus.service")
        fake_service.BusName = lambda *_args: object()
        fake_mainloop = types.ModuleType("dbus.mainloop")
        fake_glib_module = types.ModuleType("dbus.mainloop.glib")
        fake_glib_module.DBusGMainLoop = lambda **_kwargs: object()
        fake_mainloop.glib = fake_glib_module
        fake_dbus.service = fake_service
        fake_dbus.mainloop = fake_mainloop
        fake_dbus.SystemBus = lambda: bus

        fake_gi = types.ModuleType("gi")
        fake_gi.__path__ = []
        fake_repository = types.ModuleType("gi.repository")
        fake_repository.GLib = FakeGLib
        fake_gi.repository = fake_repository

        fake_service_object = types.SimpleNamespace(
            remove_from_connection=lambda: None
        )
        modules = {
            "dbus": fake_dbus,
            "dbus.service": fake_service,
            "dbus.mainloop": fake_mainloop,
            "dbus.mainloop.glib": fake_glib_module,
            "gi": fake_gi,
            "gi.repository": fake_repository,
        }

        with patch.dict(sys.modules, modules), patch.object(
            daemon_runtime, "_build_core", return_value=(core, types.SimpleNamespace())
        ), patch.object(
            daemon_runtime, "PolicyDBusObject", return_value=fake_service_object
        ), patch.object(
            daemon_runtime,
            "ReconcileCoalescer",
            side_effect=lambda reconcile, idle_add, logger: types.SimpleNamespace(
                request=reasons.append
            ),
        ), patch(
            "tm2119_power.acpi_events.AcpiEventListener",
            side_effect=OSError("no acpi in tests"),
        ):
            daemon_runtime.run_daemon(object())

        initialize_index = next(
            index for index, event in enumerate(events) if event[0] == "initialize"
        )
        registered_before = [
            kwargs
            for kind, _signal, kwargs in events[:initialize_index]
            if kind == "register"
        ]
        self.assertTrue(
            any(
                kwargs.get("signal_name") == "PropertiesChanged"
                and kwargs.get("path") == PPD_PATH
                and kwargs.get("bus_name") == PPD_DEST
                for kwargs in registered_before
            )
        )
        self.assertTrue(
            any(
                kwargs.get("signal_name") == "PropertiesChanged"
                and kwargs.get("path") == DISPLAY_DEVICE_PATH
                and kwargs.get("bus_name") == UPOWER_DEST
                for kwargs in registered_before
            )
        )
        self.assertTrue(
            any(
                kwargs.get("signal_name") == "NameOwnerChanged"
                and kwargs.get("arg0") == PPD_DEST
                for kwargs in registered_before
            )
        )
        self.assertTrue(
            any(
                kwargs.get("signal_name") == "NameOwnerChanged"
                and kwargs.get("arg0") == UPOWER_DEST
                for kwargs in registered_before
            )
        )

        # An AC change during initialization reached the registered handler.
        self.assertEqual(
            core.upower_signals[0][0], DISPLAY_DEVICE_PATH
        )
        self.assertEqual(core.upower_signals[0][2], {"Online": True})

        # The path discovered by initial reconciliation is subscribed afterwards.
        startup_index = next(
            index
            for index, event in enumerate(events)
            if event[0] == "register"
            and event[1] == "PropertiesChanged"
            and event[2].get("path") == "/line/startup"
        )
        self.assertGreater(startup_index, initialize_index)
        self.assertEqual(core.initialized, 1)
        self.assertEqual(core.stopped, 1)


if __name__ == "__main__":
    unittest.main()
