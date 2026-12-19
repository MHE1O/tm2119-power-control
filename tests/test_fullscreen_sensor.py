import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.fullscreen_sensor import (
    ExtensionSensor,
    FocusedWindowState,
    FullscreenSensor,
    SensorUnavailable,
    X11EwmhSensor,
    discover_x11_environment,
    parse_active_window_id,
    parse_extension_reply,
    parse_fullscreen_properties,
    parse_wmctrl_windows,
)


class ParserTests(unittest.TestCase):
    def test_parse_extension_reply(self):
        state = parse_extension_reply("(true, uint32 1234, 'steam')")
        self.assertEqual(state, FocusedWindowState(True, 1234, "steam", "extension"))
        self.assertEqual(
            parse_extension_reply("(false, uint32 0, '')"),
            FocusedWindowState(False, 0, "", "extension"),
        )
        self.assertEqual(
            parse_extension_reply("(true, 42, 'game.exe')").pid, 42
        )
        self.assertEqual(
            parse_extension_reply("(true, uint32 7, 'it\\'s')").wm_class,
            "it's",
        )
        for bad in ("", "true", "(true, 1, 'unterminated)", "(maybe, 1, 'x')"):
            with self.subTest(bad=bad):
                with self.assertRaises(SensorUnavailable):
                    parse_extension_reply(bad)

    def test_parse_active_window_id(self):
        self.assertEqual(
            parse_active_window_id(
                "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007\n"
            ),
            0x3A00007,
        )
        self.assertIsNone(
            parse_active_window_id("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0\n")
        )
        self.assertIsNone(
            parse_active_window_id("_NET_ACTIVE_WINDOW:  not found.\n")
        )
        with self.assertRaises(SensorUnavailable):
            parse_active_window_id("garbage")

    def test_parse_wmctrl_windows(self):
        text = (
            "0x03a00007  0  1234  0    0    1920 1080  game.exe.Game  hostname  Game Title\n"
            "0x03a00008 -1  5678  0    0    800  600   steamwebhelper.steam  hostname  Steam\n"
        )
        windows = parse_wmctrl_windows(text)
        self.assertEqual(windows[0x03A00007], (1234, "game.exe.Game"))
        self.assertEqual(windows[0x03A00008], (5678, "steamwebhelper.steam"))
        self.assertEqual(parse_wmctrl_windows("garbage\n"), {})

    def test_parse_fullscreen_properties(self):
        text = (
            "_NET_WM_PID(CARDINAL) = 1234\n"
            "_NET_WM_STATE(ATOM) = _NET_WM_STATE_FULLSCREEN\n"
        )
        self.assertEqual(parse_fullscreen_properties(text), (True, 1234))
        self.assertEqual(
            parse_fullscreen_properties("_NET_WM_STATE(ATOM) = \n"), (False, None)
        )
        self.assertEqual(
            parse_fullscreen_properties(
                "_NET_WM_STATE(ATOM) = _NET_WM_STATE_FULLSCREEN_MONITORS\n"
            ),
            (False, None),
        )


class FakeRunner:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, command, timeout, env):
        self.calls.append((list(command), timeout, dict(env or {})))
        key = command[0]
        if command[0] == "xprop" and len(command) > 2 and command[2] == "_NET_ACTIVE_WINDOW":
            key = "xprop-root"
        elif command[0] == "xprop":
            key = "xprop-window"
        value = self.responses.get(key)
        if isinstance(value, BaseException):
            raise value
        if isinstance(value, SimpleNamespace):
            return value
        return SimpleNamespace(returncode=0, stdout=value or "", stderr="")


class X11SensorTests(unittest.TestCase):
    def session(self):
        return SimpleNamespace(uid=os.getuid(), username="user", home="/tmp", runtime_dir="/run/user/%d" % os.getuid(), bus_path="/run/user/%d/bus" % os.getuid())

    def sensor(self, responses, env=(":42", "/run/user/1000/.mutter-Xwaylandauth.abc")):
        runner = FakeRunner(responses)
        sensor = X11EwmhSensor(
            runner=runner,
            session=self.session(),
            env_provider=lambda _session: env,
        )
        return sensor, runner

    def test_fullscreen_focused_window(self):
        sensor, runner = self.sensor({
            "xprop-root": "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007\n",
            "wmctrl": "0x03a00007  0  1234  0    0    1920 1080  game.exe.Game  hostname  Game\n",
            "xprop-window": (
                "_NET_WM_STATE(ATOM) = _NET_WM_STATE_FULLSCREEN\n"
                "_NET_WM_PID(CARDINAL) = 1234\n"
            ),
        })
        state = sensor.read(timeout=0.8)
        self.assertEqual(state, FocusedWindowState(True, 1234, "game.exe.Game", "x11"))
        commands = [call[0] for call in runner.calls]
        self.assertEqual(commands[0], ["xprop", "-root", "_NET_ACTIVE_WINDOW"])
        self.assertEqual(commands[1], ["wmctrl", "-lpGx"])
        self.assertEqual(commands[2], ["xprop", "-id", "0x3a00007", "_NET_WM_STATE", "_NET_WM_PID"])
        for _command, timeout, env in runner.calls:
            self.assertLessEqual(timeout, 0.8)
            self.assertEqual(env.get("DISPLAY"), ":42")
            self.assertEqual(env.get("XAUTHORITY"), "/run/user/1000/.mutter-Xwaylandauth.abc")
            # Root/live environment values are never passed.
            self.assertNotEqual(env.get("DISPLAY"), os.environ.get("DISPLAY"))

    def test_windowed_window_reports_pid_and_class_but_not_fullscreen(self):
        sensor, runner = self.sensor({
            "xprop-root": "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007\n",
            "wmctrl": "0x03a00007  0  2345  100  0  800  600  game.exe.Game  host  Game\n",
            "xprop-window": "_NET_WM_PID(CARDINAL) = 2345\n_NET_WM_STATE(ATOM) = \n",
        })
        state = sensor.read()
        self.assertEqual(state, FocusedWindowState(False, 2345, "game.exe.Game", "x11"))
        self.assertEqual(len(runner.calls), 3)

    def test_no_active_window_returns_empty_state(self):
        sensor, runner = self.sensor({
            "xprop-root": "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0\n",
        })
        state = sensor.read()
        self.assertEqual(state, FocusedWindowState(False, 0, "", "x11"))
        self.assertEqual([call[0] for call in runner.calls], [["xprop", "-root", "_NET_ACTIVE_WINDOW"]])

    def test_helper_failure_and_timeout_raise_unavailable(self):
        sensor, _runner = self.sensor({
            "xprop-root": "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x3a00007\n",
            "wmctrl": SimpleNamespace(returncode=1, stdout="", stderr="cannot open display"),
        })
        with self.assertRaises(SensorUnavailable):
            sensor.read()
        sensor, _runner = self.sensor({
            "xprop-root": subprocess.TimeoutExpired(["xprop"], 0.5),
        })
        with self.assertRaises(SensorUnavailable):
            sensor.read()
        sensor, _runner = self.sensor({}, env=(None, None))
        with self.assertRaises(SensorUnavailable):
            sensor.read()

    def test_environment_discovery_uses_desktop_user_proc_and_never_root_env(self):
        if os.getuid() == 0:
            self.skipTest("root cannot exercise desktop-user uid matching")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            proc = root / "proc"
            (proc / "999").mkdir(parents=True)
            (proc / "999" / "comm").write_text("gnome-shell\n")
            (proc / "999" / "environ").write_bytes(b"HOME=/home/u\0DISPLAY=:7\0")
            runtime = root / "run"
            runtime.mkdir()
            xauth = runtime / ".mutter-Xwaylandauth.TEST"
            xauth.write_text("cookie")
            session = SimpleNamespace(uid=os.getuid(), runtime_dir=str(runtime))
            old_display = os.environ.get("DISPLAY")
            old_xauth = os.environ.get("XAUTHORITY")
            os.environ["DISPLAY"] = ":99"
            os.environ["XAUTHORITY"] = "/root/.Xauthority"
            try:
                display, discovered = discover_x11_environment(
                    session, proc_root=proc
                )
            finally:
                if old_display is None:
                    os.environ.pop("DISPLAY", None)
                else:
                    os.environ["DISPLAY"] = old_display
                if old_xauth is None:
                    os.environ.pop("XAUTHORITY", None)
                else:
                    os.environ["XAUTHORITY"] = old_xauth
            self.assertEqual(display, ":7")
            self.assertEqual(discovered, str(xauth))
            self.assertIsNone(discover_x11_environment(SimpleNamespace(uid=0, runtime_dir=str(runtime)), proc_root=proc)[0])
            # Without a user process exposing DISPLAY, root env is not consulted.
            empty_proc = root / "empty-proc"
            empty_proc.mkdir()
            self.assertEqual(
                discover_x11_environment(session, proc_root=empty_proc)[0],
                None,
            )


class ExtensionSensorTests(unittest.TestCase):
    def test_extension_sensor_calls_gdbus_and_parses(self):
        calls = []

        def runner(command, timeout, env):
            calls.append((command, timeout, env))
            return SimpleNamespace(returncode=0, stdout="(true, uint32 99, 'game.exe')\n", stderr="")

        sensor = ExtensionSensor(runner=runner)
        state = sensor.read(timeout=0.5)
        self.assertEqual(state, FocusedWindowState(True, 99, "game.exe", "extension"))
        command, timeout, env = calls[0]
        self.assertEqual(command[:4], ["gdbus", "call", "--session", "--dest"])
        self.assertIn("org.tm2119.PowerProfile.GetFocusedWindowState", command)
        self.assertLessEqual(timeout, 0.5)
        self.assertIsNone(env)

    def test_extension_errors_are_unavailable(self):
        def failing(command, timeout, env):
            return SimpleNamespace(returncode=1, stdout="", stderr="org.freedesktop.DBus.Error.UnknownMethod")

        with self.assertRaises(SensorUnavailable):
            ExtensionSensor(runner=failing).read()

        def timing_out(command, timeout, env):
            raise subprocess.TimeoutExpired(["gdbus"], timeout)

        with self.assertRaises(SensorUnavailable):
            ExtensionSensor(runner=timing_out).read()


class OrchestratorTests(unittest.TestCase):
    class Source:
        def __init__(self, result=None, error=None, sleep_timeout=False):
            self.result = result
            self.error = error
            self.sleep_timeout = sleep_timeout
            self.calls = 0
            self.timeouts = []

        def read(self, timeout=None):
            self.calls += 1
            self.timeouts.append(timeout)
            if self.sleep_timeout and timeout is not None:
                time.sleep(max(0.0, float(timeout)))
            if self.error is not None:
                raise self.error
            return self.result

    def test_extension_preferred_and_x11_fallback(self):
        extension = self.Source(result=FocusedWindowState(True, 10, "game", "extension"))
        x11 = self.Source(result=FocusedWindowState(True, 20, "other", "x11"))
        sensor = FullscreenSensor(extension=extension, x11=x11)
        state = sensor.read()
        self.assertEqual(state.pid, 10)
        self.assertEqual(state.source, "extension")
        self.assertEqual(x11.calls, 0)

        extension = self.Source(error=SensorUnavailable("no extension"))
        x11 = self.Source(result=FocusedWindowState(True, 20, "other", "x11"))
        sensor = FullscreenSensor(extension=extension, x11=x11)
        state = sensor.read()
        self.assertEqual(state.pid, 20)
        self.assertEqual(state.source, "x11")
        self.assertEqual(extension.calls, 1)
        self.assertEqual(x11.calls, 1)

    def test_extension_windowed_result_does_not_fall_back(self):
        extension = self.Source(result=FocusedWindowState(False, 10, "game", "extension"))
        x11 = self.Source(result=FocusedWindowState(True, 20, "other", "x11"))
        state = FullscreenSensor(extension=extension, x11=x11).read()
        self.assertFalse(state.fullscreen)
        self.assertEqual(state.pid, 10)
        self.assertEqual(x11.calls, 0)

    def test_extension_timeout_leaves_budget_for_x11_fallback(self):
        extension = self.Source(
            error=subprocess.TimeoutExpired(["gdbus"], 0.4),
            sleep_timeout=True,
        )
        x11 = self.Source(result=FocusedWindowState(True, 20, "other", "x11"))
        sensor = FullscreenSensor(extension=extension, x11=x11)
        started = time.monotonic()
        state = sensor.read()
        elapsed = time.monotonic() - started
        self.assertEqual(state.source, "x11")
        self.assertEqual(state.pid, 20)
        self.assertEqual(extension.calls, 1)
        self.assertEqual(x11.calls, 1)
        # The default 0.8 s budget caps the extension at 0.4 s and still leaves
        # a positive X11 share after an extension timeout.
        self.assertGreater(extension.timeouts[0], 0.0)
        self.assertLessEqual(extension.timeouts[0], 0.4 + 1e-6)
        self.assertGreater(x11.timeouts[0], 0.0)
        self.assertLessEqual(x11.timeouts[0], 0.8)
        self.assertLessEqual(elapsed, 0.8)

    def test_smaller_caller_timeout_splits_budget_proportionally(self):
        extension = self.Source(
            error=SensorUnavailable("extension timed out"),
            sleep_timeout=True,
        )
        x11 = self.Source(error=SensorUnavailable("x11 down"))
        sensor = FullscreenSensor(extension=extension, x11=x11)
        with self.assertRaises(SensorUnavailable) as captured:
            sensor.read(timeout=0.4)
        message = str(captured.exception)
        self.assertIn("extension", message)
        self.assertIn("x11", message)
        self.assertLessEqual(extension.timeouts[0], 0.2 + 1e-6)
        self.assertGreater(x11.timeouts[0], 0.0)

    def test_both_unavailable_raises_with_both_sources(self):
        extension = self.Source(error=SensorUnavailable("extension down"))
        x11 = self.Source(error=SensorUnavailable("x11 down"))
        with self.assertRaises(SensorUnavailable) as captured:
            FullscreenSensor(extension=extension, x11=x11).read()
        self.assertIn("extension", str(captured.exception))
        self.assertIn("x11", str(captured.exception))


if __name__ == "__main__":
    unittest.main()
