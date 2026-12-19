import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

import optimizulina
from tm2119_power.activity import (
    PerfAppDetector,
    SteamActivity,
    SteamActivityTracker,
    SteamScanner,
    UnifiedGameScanner,
    steam_app_ids_for_process,
)
from tm2119_power.inhibit import InhibitionManager


class Fixture:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cgroup = self.root / "cgroup"
        self.proc = self.root / "proc"
        self.app_slice = (
            self.cgroup
            / "user.slice"
            / "user-1000.slice"
            / "user@1000.service"
            / "app.slice"
        )
        self.app_slice.mkdir(parents=True)
        self.proc.mkdir(parents=True)

    def cleanup(self):
        self.temp.cleanup()

    def scope(self, name, pids=()):
        path = self.app_slice / name
        path.mkdir()
        (path / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
        return path

    def process(self, pid, comm, cmdline=(), environ=None):
        path = self.proc / str(pid)
        path.mkdir(parents=True, exist_ok=True)
        (path / "comm").write_text(comm + "\n")
        raw_cmd = b"\0".join(arg.encode() for arg in cmdline) + (b"\0" if cmdline else b"")
        (path / "cmdline").write_bytes(raw_cmd)
        env_items = []
        for key, value in (environ or {}).items():
            env_items.append(f"{key}={value}".encode())
        (path / "environ").write_bytes(b"\0".join(env_items) + (b"\0" if env_items else b""))


class SteamDetectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()

    def tearDown(self):
        self.fixture.cleanup()

    def test_native_linux_game_in_steam_scope(self):
        self.fixture.process(101, "factorio", ["/game/factorio"], {"SteamAppId": "427520"})
        self.fixture.scope("app-gnome-steam-12345.scope", [101])
        result = SteamScanner(self.fixture.cgroup, self.fixture.proc).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.app_ids, ("427520",))
        self.assertEqual(result.pids, (101,))
        self.assertEqual(result.uids, (1000,))
        self.assertFalse(result.used_fallback)

    def test_flatpak_steam_scope_case_insensitive(self):
        self.fixture.process(102, "game", ["/game/run"], {"SteamAppId": "1234"})
        self.fixture.scope("app-flatpak-com.valvesoftware.STEAM-999.scope", [102])
        result = SteamScanner(self.fixture.cgroup, self.fixture.proc).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.app_ids, ("1234",))
        self.assertFalse(result.used_fallback)

    def test_fallback_scan_when_no_steam_named_scope(self):
        self.fixture.process(103, "cs2", ["/game/cs2"], {"SteamAppId": "730"})
        self.fixture.scope("app-gnome-org.gnome.Terminal-111.scope", [103])
        result = SteamScanner(self.fixture.cgroup, self.fixture.proc).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.app_ids, ("730",))
        self.assertTrue(result.used_fallback)

    def test_proton_game_markers(self):
        self.fixture.process(104, "game.exe", ["/game/game.exe"], {"SteamGameId": "620"})
        self.fixture.process(105, "helper", ["/bin/helper", "SteamLaunch", "AppId=570"])
        self.fixture.scope("app-gnome-steam-12345.scope", [104, 105])
        result = SteamScanner(self.fixture.cgroup, self.fixture.proc).scan()
        self.assertTrue(result.active)
        self.assertIn("620", result.app_ids)
        self.assertIn("570", result.app_ids)

    def test_steam_client_and_webhelper_only_are_not_games(self):
        self.fixture.process(106, "steam", ["/usr/bin/steam"], {"SteamAppId": "0"})
        self.fixture.process(107, "steamwebhelper", ["/usr/lib/steamwebhelper"], {"SteamAppId": "123"})
        self.fixture.process(108, "pressure-vessel", ["/pressure-vessel"], {"SteamAppId": "456"})
        self.fixture.process(109, "proton", ["/proton"], {"SteamGameId": "789"})
        self.fixture.scope("app-gnome-steam-12345.scope", [106, 107, 108, 109])
        result = SteamScanner(self.fixture.cgroup, self.fixture.proc).scan()
        self.assertFalse(result.active)
        self.assertEqual(result.app_ids, ())

    def test_zero_steam_app_id_is_ignored(self):
        self.fixture.process(110, "game", ["/game"], {"SteamAppId": "0", "SteamGameId": "0"})
        self.fixture.scope("app-gnome-steam-1.scope", [110])
        self.assertFalse(SteamScanner(self.fixture.cgroup, self.fixture.proc).scan().active)

    def test_steam_launch_appid_marker(self):
        self.fixture.process(111, "game", ["/game", "SteamLaunch", "AppId=400"])
        self.fixture.scope("app-gnome-steam-1.scope", [111])
        result = SteamScanner(self.fixture.cgroup, self.fixture.proc).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.app_ids, ("400",))


class SteamActivityTrackerTests(unittest.TestCase):
    def test_handoff_inside_grace_and_exit_after_grace(self):
        clock = {"now": 0.0}
        results = []

        class Scanner:
            def scan(self):
                return results.pop(0)

        tracker = SteamActivityTracker(Scanner(), grace_seconds=3.0, clock=lambda: clock["now"])
        results.append(SteamActivity(True, ("100",), (1,), (1000,)))
        self.assertTrue(tracker.update())
        self.assertEqual(tracker.app_ids, ("100",))

        results.append(SteamActivity(False))
        self.assertTrue(tracker.update())  # immediate absence still inside grace
        clock["now"] = 1.5
        results.append(SteamActivity(True, ("200",), (2,), (1000,)))
        self.assertTrue(tracker.update())
        self.assertEqual(tracker.app_ids, ("200",))

        results.append(SteamActivity(False))
        self.assertTrue(tracker.update())
        clock["now"] = 4.0
        results.append(SteamActivity(False))
        self.assertTrue(tracker.update())  # 2.5 s absence < 3 s
        clock["now"] = 4.6
        results.append(SteamActivity(False))
        self.assertFalse(tracker.update())  # > 3 s
        self.assertEqual(tracker.app_ids, ())

    def test_process_marker_parser_rejects_ignored_names(self):
        fixture = Fixture()
        try:
            fixture.process(201, "steamwebhelper", ["/x/steamwebhelper"], {"SteamAppId": "10"})
            fixture.process(202, "game", ["/x/game"], {"SteamAppId": "20"})
            self.assertEqual(steam_app_ids_for_process(fixture.proc, 201), ())
            self.assertEqual(steam_app_ids_for_process(fixture.proc, 202), ("20",))
        finally:
            fixture.cleanup()


class PerfAppDetectorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.desktop = self.fixture.root / "applications"
        self.desktop.mkdir()

    def tearDown(self):
        self.fixture.cleanup()

    def write_desktop(self, filename, content):
        (self.desktop / filename).write_text(
            "[Desktop Entry]\nType=Application\n" + content
        )

    def detector(self, app_ids):
        return PerfAppDetector(
            app_ids,
            cgroup_root=self.fixture.cgroup,
            desktop_dirs=[self.desktop],
        )

    def test_gnome_launched_app_matches_exact_app_id(self):
        self.write_desktop("org.gnome.Calculator.desktop", "Exec=gnome-calculator\n")
        self.fixture.process(301, "gnome-calculator", ["gnome-calculator"])
        self.fixture.scope("app-gnome-org.gnome.Calculator-123.scope", [301])
        result = self.detector(["org.gnome.Calculator"]).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.matched_apps, ("org.gnome.Calculator",))

    def test_flatpak_app_exact_match_no_false_positive(self):
        self.fixture.process(302, "spotify", ["spotify"])
        self.fixture.scope("app-flatpak-com.spotify.Client-123.scope", [302])
        self.fixture.process(303, "other", ["other"])
        self.fixture.scope("app-flatpak-com.other.Client-456.scope", [303])
        result = self.detector(["com.spotify.Client"]).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.matched_apps, ("com.spotify.Client",))
        self.assertEqual(len(result.scopes), 1)

    def test_wrapper_exec_basename_is_not_used(self):
        self.write_desktop("firefox.desktop", "Exec=firefox-wrapper --flag\n")
        self.fixture.process(304, "firefox-wrapper", ["firefox-wrapper"])
        self.fixture.scope("app-gnome-firefox-123.scope", [304])
        result = self.detector(["firefox.desktop"]).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.matched_apps, ("firefox.desktop",))

    def test_missing_desktop_file_still_matches_by_id(self):
        self.fixture.process(305, "missing", ["missing"])
        self.fixture.scope("app-flatpak-org.example.Missing-123.scope", [305])
        result = self.detector(["org.example.Missing"]).scan()
        self.assertTrue(result.active)

    def test_desktop_metadata_x_flatpak_resolves_alias(self):
        self.write_desktop("org.example.Alias.desktop", "Exec=alias\nX-Flatpak=com.example.Real\n")
        self.fixture.process(306, "real", ["real"])
        self.fixture.scope("app-flatpak-com.example.Real-123.scope", [306])
        result = self.detector(["org.example.Alias.desktop"]).scan()
        self.assertTrue(result.active)
        self.assertEqual(result.matched_apps, ("org.example.Alias.desktop",))

    def test_empty_list_disables_scanning(self):
        self.fixture.process(307, "calc", ["calc"])
        self.fixture.scope("app-gnome-org.gnome.Calculator-123.scope", [307])
        result = self.detector([]).scan()
        self.assertFalse(result.active)
        self.assertFalse(result.scanned)

    def test_no_matching_process_or_empty_scope_is_inactive(self):
        self.fixture.process(308, "calc", ["calc"])
        self.fixture.scope("app-gnome-org.gnome.Calculator-123.scope", [])
        self.fixture.scope("app-gnome-org.gnome.Other-124.scope", [308])
        result = self.detector(["org.gnome.Calculator"]).scan()
        self.assertFalse(result.active)


class FakeInhibitionClient:
    def __init__(self, fail=False):
        self.fail = fail
        self.acquired = []
        self.released = []
        self.attempts = 0

    def acquire(self, uid=None):
        self.attempts += 1
        if self.fail:
            raise RuntimeError("no inhibition interfaces")
        handles = {"uid": uid}
        self.acquired.append(uid)
        return handles

    def release(self, handles):
        self.released.append(handles)


class InhibitionManagerTests(unittest.TestCase):
    def test_acquire_once_release_on_end_and_stop(self):
        client = FakeInhibitionClient()
        manager = InhibitionManager(client, enabled=True)
        manager.reconcile(True, 1000)
        manager.reconcile(True, 1000)
        self.assertTrue(manager.active)
        self.assertEqual(client.acquired, [1000])
        manager.reconcile(False, 1000)
        self.assertFalse(manager.active)
        self.assertEqual(len(client.released), 1)

        manager.reconcile(True, 1000)
        self.assertTrue(manager.active)
        manager.release()
        self.assertFalse(manager.active)
        self.assertEqual(len(client.released), 2)

    def test_unavailable_interface_logs_and_does_not_raise(self):
        client = FakeInhibitionClient(fail=True)
        manager = InhibitionManager(client, enabled=True)
        with self.assertLogs("tm2119-power", level="WARNING") as captured:
            manager.reconcile(True, 1000)
        self.assertIn("Could not inhibit", "\n".join(captured.output))
        self.assertFalse(manager.active)
        # Failure is not retried repeatedly for the same activity state.
        manager.reconcile(True, 1000)
        self.assertEqual(client.attempts, 1)
        manager.reconcile(False, 1000)
        manager.reconcile(True, 1000)
        self.assertEqual(client.attempts, 2)

    def test_disabled_never_acquires(self):
        client = FakeInhibitionClient()
        manager = InhibitionManager(client, enabled=False)
        manager.reconcile(True, 1000)
        self.assertFalse(manager.active)
        self.assertEqual(client.acquired, [])


class UnifiedGameScannerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.conf = self.fixture.root / "dmem-priority.conf"
        self.conf.write_text("")

    def tearDown(self):
        self.fixture.cleanup()

    def scanner(self):
        return UnifiedGameScanner(
            self.fixture.cgroup,
            self.fixture.proc,
            settings_path=self.conf,
        )

    def test_launcher_and_wine_games_are_detected_with_uids(self):
        self.fixture.process(401, "lutris", ["/usr/bin/lutris"])
        self.fixture.scope("app-gnome-lutris-1.scope", [401])
        self.fixture.process(402, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        self.fixture.scope("app-gnome-mygame-2.scope", [402])
        result = self.scanner().scan()
        self.assertTrue(result.active)
        self.assertEqual(
            set(result.scopes),
            {"app-gnome-lutris-1.scope", "app-gnome-mygame-2.scope"},
        )
        self.assertEqual(result.uids, (1000,))
        self.assertEqual(
            set(result.pid_scopes),
            {(401, "app-gnome-lutris-1.scope"), (402, "app-gnome-mygame-2.scope")},
        )

    def test_flatpak_steam_scope_only_while_marked_game_runs(self):
        self.fixture.process(403, "steamwebhelper", ["/steamwebhelper", "SteamAppId=0"])
        self.fixture.scope("app-flatpak-com.valvesoftware.Steam-77.scope", [403])
        self.assertFalse(self.scanner().scan().active)
        self.fixture.process(404, "game.exe", ["/game/game.exe"], {"SteamAppId": "730"})
        (self.fixture.app_slice / "app-flatpak-com.valvesoftware.Steam-77.scope" / "cgroup.procs").write_text("404\n")
        result = self.scanner().scan()
        self.assertTrue(result.active)
        self.assertIn("app-flatpak-com.valvesoftware.Steam-77.scope", result.scopes)
        self.assertEqual(result.app_ids, ("730",))

    def test_helper_only_scopes_do_not_activate(self):
        self.fixture.process(405, "protonfixes", ["/opt/protonfixes/run.py"])
        self.fixture.process(406, "steamwebhelper", ["/steamwebhelper"])
        self.fixture.scope("app-gnome-steam-123.scope", [405, 406])
        self.fixture.process(407, "dsh", ["/opt/dsh/dsh"])
        self.fixture.scope("app-gnome-dsh-1.scope", [407])
        result = self.scanner().scan()
        self.assertFalse(result.active)
        self.assertEqual(result.app_ids, ())
        self.assertEqual(result.scopes, ())

    def test_helper_only_lutris_scope_with_steam_marker_is_not_a_game(self):
        self.fixture.process(
            430,
            "lutris-wrapper",
            ["/usr/bin/lutris-wrapper"],
            {"SteamAppId": "730"},
        )
        self.fixture.scope("app-gnome-lutris-7.scope", [430])
        detected = optimizulina.detect_games(
            self.fixture.cgroup,
            self.fixture.proc,
            settings=optimizulina.DetectionSettings(),
        )
        self.assertFalse(detected.active)
        result = self.scanner().scan()
        self.assertFalse(result.active)
        self.assertEqual(result.scopes, ())
        self.assertEqual(result.app_ids, ())
        self.assertEqual(result.pids, ())
        self.assertEqual(result.uids, ())
        self.assertEqual(result.pid_scopes, ())
        self.assertFalse(result.used_fallback)

    def test_marker_game_outside_steam_scope_uses_fallback_and_detector_fields(self):
        self.fixture.process(431, "cs2", ["/game/cs2"], {"SteamAppId": "730"})
        self.fixture.scope("app-gnome-org.gnome.Terminal-1.scope", [431])
        detected = optimizulina.detect_games(
            self.fixture.cgroup,
            self.fixture.proc,
            settings=optimizulina.DetectionSettings(),
        )
        result = self.scanner().scan()
        self.assertEqual(result.active, detected.active)
        self.assertTrue(result.active)
        self.assertEqual(result.scopes, detected.game_scopes)
        self.assertEqual(result.app_ids, detected.app_ids)
        self.assertEqual(result.pids, detected.pids)
        self.assertEqual(result.uids, detected.uids)
        self.assertEqual(result.pid_scopes, detected.pid_scopes)
        self.assertEqual(result.scopes, ("app-gnome-org.gnome.Terminal-1.scope",))
        self.assertEqual(result.app_ids, ("730",))
        self.assertTrue(result.used_fallback)

    def test_cross_source_handoff_inside_grace_and_uid(self):
        self.fixture.process(410, "game.exe", ["/game/game.exe"], {"SteamAppId": "100"})
        self.fixture.scope("app-gnome-steam-1.scope", [410])
        scanner = self.scanner()
        clock = {"now": 0.0}
        tracker = SteamActivityTracker(scanner, grace_seconds=3.0, clock=lambda: clock["now"])
        self.assertTrue(tracker.update())
        self.assertEqual(tracker.uids, (1000,))
        self.assertIn("app-gnome-steam-1.scope", tracker.scopes)
        # Hand off from a Steam source to a Lutris/Wine source within grace.
        (self.fixture.app_slice / "app-gnome-steam-1.scope" / "cgroup.procs").write_text("")
        self.fixture.process(411, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        self.fixture.scope("app-gnome-lutris-9.scope", [411])
        clock["now"] = 1.0
        self.assertTrue(tracker.update())
        self.assertEqual(tracker.scopes, ("app-gnome-lutris-9.scope",))
        self.assertEqual(tracker.uids, (1000,))
        # After the replacement also exits, grace expires and activity ends.
        (self.fixture.app_slice / "app-gnome-lutris-9.scope" / "cgroup.procs").write_text("")
        clock["now"] = 2.0
        self.assertTrue(tracker.update())
        clock["now"] = 5.1
        self.assertFalse(tracker.update())
        self.assertEqual(tracker.scopes, ())

    def test_settings_toggle_disables_wine_scan_only(self):
        self.conf.write_text("DETECT_WINE_PROTON=0\n")
        self.fixture.process(420, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        self.fixture.scope("app-gnome-wineapp-1.scope", [420])
        self.assertFalse(self.scanner().scan().active)
        self.fixture.process(421, "lutris", ["/usr/bin/lutris"])
        self.fixture.scope("app-gnome-lutris-2.scope", [421])
        result = self.scanner().scan()
        self.assertTrue(result.active)
        self.assertEqual(result.scopes, ("app-gnome-lutris-2.scope",))


if __name__ == "__main__":
    unittest.main()
