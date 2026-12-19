import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

import optimizulina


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

    def process(self, pid, comm, cmdline=(), environ=None, cgroup=None):
        path = self.proc / str(pid)
        path.mkdir(parents=True, exist_ok=True)
        (path / "comm").write_text(comm + "\n")
        raw_cmd = b"\0".join(arg.encode() for arg in cmdline) + (b"\0" if cmdline else b"")
        (path / "cmdline").write_bytes(raw_cmd)
        env_items = []
        for key, value in (environ or {}).items():
            env_items.append(f"{key}={value}".encode())
        (path / "environ").write_bytes(b"\0".join(env_items) + (b"\0" if env_items else b""))
        if cgroup is None:
            cgroup = (
                "0::/user.slice/user-1000.slice/user@1000.service/"
                "app.slice/app-gnome-lutris-1.scope\n"
            )
        (path / "cgroup").write_text(cgroup)


class DetectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()

    def tearDown(self):
        self.fixture.cleanup()

    def detect(self, **kwargs):
        return optimizulina.detect_games(
            self.fixture.cgroup, self.fixture.proc, **kwargs
        )

    def test_steam_per_game_scope_is_game(self):
        self.fixture.process(101, "game.exe", ["/game/game.exe"])
        self.fixture.scope("app-steam-app362890-123.scope", [101])
        result = self.detect()
        self.assertTrue(result.active)
        self.assertEqual(result.game_scopes, ("app-steam-app362890-123.scope",))
        self.assertEqual(result.uids, (1000,))
        self.assertIn("glob", result.scopes[0].reasons)

    def test_native_and_flatpak_steam_marked_games(self):
        self.fixture.process(102, "factorio", ["/game/factorio"], {"SteamAppId": "427520"})
        self.fixture.scope("app-gnome-steam-123.scope", [102])
        self.fixture.process(103, "game.exe", ["/game/game.exe"], {"SteamGameId": "620"})
        self.fixture.scope("app-flatpak-com.valvesoftware.Steam-999.scope", [103])
        result = self.detect()
        self.assertTrue(result.active)
        self.assertEqual(set(result.game_scopes), {
            "app-gnome-steam-123.scope",
            "app-flatpak-com.valvesoftware.Steam-999.scope",
        })
        self.assertEqual(set(result.app_ids), {"427520", "620"})
        self.assertFalse(result.used_fallback)

    def test_steam_client_and_proton_helpers_are_not_games(self):
        self.fixture.process(106, "steam", ["/usr/bin/steam"], {"SteamAppId": "0"})
        self.fixture.process(107, "steamwebhelper", ["/usr/lib/steamwebhelper"], {"SteamAppId": "123"})
        self.fixture.process(108, "pressure-vessel", ["/pressure-vessel"], {"SteamAppId": "456"})
        self.fixture.process(109, "proton", ["/proton"], {"SteamGameId": "789"})
        self.fixture.process(110, "protonfixes", ["/opt/protonfixes/run.py"])
        self.fixture.scope("app-gnome-steam-123.scope", [106, 107, 108, 109, 110])
        self.fixture.scope("app-flatpak-com.valvesoftware.Steam-1.scope", [107])
        result = self.detect()
        self.assertFalse(result.active)
        self.assertEqual(result.game_scopes, ())
        self.assertEqual(result.app_ids, ())

    def test_launcher_scopes_are_games(self):
        launchers = {
            "app-gnome-lutris-1.scope": "lutris",
            "app-heroic-2.scope": "heroic",
            "app-gnome-bottles-3.scope": "bottles",
            "app-gamescope-4.scope": "gamescope",
        }
        pid = 300
        for scope, comm in launchers.items():
            self.fixture.process(pid, comm, [f"/usr/bin/{comm}"])
            self.fixture.scope(scope, [pid])
            pid += 1
        result = self.detect()
        self.assertTrue(result.active)
        self.assertEqual(set(result.game_scopes), set(launchers))
        self.assertEqual(set(result.uids), {1000})

    def test_wine_or_proton_game_outside_launcher_scope(self):
        self.fixture.process(201, "wine64-preloade", ["/usr/bin/wine64-preloader"])
        self.fixture.scope("app-gnome-mygame-1.scope", [201])
        self.fixture.process(202, "proton-custom", ["/opt/proton-custom/bin"])
        self.fixture.scope("app-gnome-othergame-2.scope", [202])
        result = self.detect()
        self.assertEqual(set(result.game_scopes), {
            "app-gnome-mygame-1.scope",
            "app-gnome-othergame-2.scope",
        })
        self.assertIn("wine-proton", result.scopes[0].reasons)

    def test_launcher_helper_only_scope_is_not_a_game(self):
        self.fixture.process(310, "lutris-wrapper", ["/usr/bin/lutris-wrapper"])
        self.fixture.scope("app-gnome-lutris-5.scope", [310])
        self.fixture.process(311, "steam-launch-wrapper", ["/usr/bin/steam-launch-wrapper"])
        self.fixture.scope("app-gnome-heavy-6.scope", [311])
        result = self.detect()
        self.assertFalse(result.active)
        self.assertEqual(result.game_scopes, ())

    def test_helper_only_lutris_scope_with_steam_markers_is_not_a_game(self):
        self.fixture.process(
            315,
            "lutris-wrapper",
            ["/usr/bin/lutris-wrapper", "SteamLaunch", "AppId=730"],
            {"SteamAppId": "730"},
        )
        self.fixture.scope("app-gnome-lutris-7.scope", [315])
        result = self.detect()
        self.assertFalse(result.active)
        self.assertEqual(result.game_scopes, ())
        self.assertEqual(result.app_ids, ())
        self.assertEqual(result.scopes, ())

    def test_protonfixes_and_dsh_helpers_are_not_games(self):
        self.fixture.process(301, "protonfixes", ["python3", "/home/u/.local/share/protonfixes/run.py"])
        self.fixture.scope("app-gnome-dsh-1.scope", [301])
        self.fixture.process(302, "dsh", ["/opt/dsh/dsh"])
        self.fixture.process(303, "protonfixes", ["/opt/protonfixes/protonfixes"])
        self.fixture.scope("app-gnome-dshdesktop-2.scope", [302, 303])
        self.fixture.scope("app-gnome-lutris-3.scope", [303])
        result = self.detect()
        self.assertFalse(result.active)
        self.assertEqual(result.game_scopes, ())

    def test_protonfixes_in_steam_dsh_scope_does_not_become_game(self):
        self.fixture.process(401, "python3", ["python3", "/home/u/protonfixes/main.py"])
        self.fixture.process(402, "reaper", ["/reaper"])
        self.fixture.scope("app-gnome-steam-123.scope", [401, 402])
        result = self.detect()
        self.assertFalse(result.active)

    def test_extra_globs_and_detect_wine_toggle(self):
        self.fixture.process(501, "mygame", ["/opt/mygame"])
        self.fixture.scope("app-gnome-mygame-9.scope", [501])
        self.fixture.process(502, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        self.fixture.scope("app-gnome-wineapp-10.scope", [502])
        settings = optimizulina.DetectionSettings(
            extra_game_globs=("app-gnome-mygame-*.scope",),
            detect_wine_proton=False,
        )
        result = self.detect(settings=settings)
        self.assertEqual(result.game_scopes, ("app-gnome-mygame-9.scope",))

    def test_empty_and_inactive_scopes_are_not_games(self):
        self.fixture.scope("app-gnome-lutris-1.scope", [])
        self.fixture.scope("app-steam-app1-2.scope", [])
        self.assertFalse(self.detect().active)

    def test_steam_marker_fallback_in_non_steam_scope(self):
        self.fixture.process(601, "cs2", ["/game/cs2"], {"SteamAppId": "730"})
        self.fixture.scope("app-gnome-org.gnome.Terminal-1.scope", [601])
        result = self.detect()
        self.assertTrue(result.active)
        self.assertEqual(result.game_scopes, ("app-gnome-org.gnome.Terminal-1.scope",))
        self.assertEqual(result.app_ids, ("730",))
        self.assertTrue(result.used_fallback)

    def test_pid_to_scope_and_uid_helpers(self):
        self.fixture.process(701, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        self.assertEqual(optimizulina.pid_to_scope(701, self.fixture.proc),
                         "app-gnome-lutris-1.scope")
        self.assertEqual(optimizulina.pid_uid(701, self.fixture.proc), 1000)
        self.assertIsNone(optimizulina.pid_to_scope(99999, self.fixture.proc))
        self.assertIsNone(optimizulina.pid_to_scope(0, self.fixture.proc))
        self.assertIsNone(optimizulina.pid_uid("nope", self.fixture.proc))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.conf = self.root / "dmem-priority.conf"

    def tearDown(self):
        self.temp.cleanup()

    def test_defaults_when_missing_or_invalid(self):
        settings = optimizulina.load_detection_settings(self.conf)
        self.assertEqual(settings.extra_game_globs, ())
        self.assertTrue(settings.detect_wine_proton)
        self.assertEqual(settings.game_globs, optimizulina.DEFAULT_GAME_GLOBS)
        self.conf.write_text(
            "DETECT_WINE_PROTON = maybe\n"
            "EXTRA_GAME_GLOBS = \"unterminated\n"
            "PROTECT_MIB = 2048\n"
            "UNKNOWN = 1\n"
        )
        settings = optimizulina.load_detection_settings(self.conf)
        self.assertTrue(settings.detect_wine_proton)
        self.assertEqual(settings.extra_game_globs, ())

    def test_overrides_and_comments(self):
        self.conf.write_text(
            "# comment\n"
            "DETECT_WINE_PROTON=0\n"
            "EXTRA_GAME_GLOBS=\"app-gnome-my-game-*.scope app-other-*.scope\"\n"
            "PROTECT_MIB=1024\n"
        )
        settings = optimizulina.load_detection_settings(self.conf)
        self.assertFalse(settings.detect_wine_proton)
        self.assertEqual(settings.extra_game_globs, (
            "app-gnome-my-game-*.scope", "app-other-*.scope",
        ))
        self.assertIn("app-gnome-my-game-*.scope", settings.game_globs)

    def test_cache_reloads_on_mtime_change(self):
        self.conf.write_text("DETECT_WINE_PROTON=1\n")
        cache = optimizulina.DetectionSettingsCache(self.conf)
        self.assertTrue(cache.get().detect_wine_proton)
        self.conf.write_text("DETECT_WINE_PROTON=0\n")
        now = time.time() + 5
        os.utime(self.conf, (now, now))
        self.assertFalse(cache.get().detect_wine_proton)
        self.conf.write_text("DETECT_WINE_PROTON=1\nEXTRA_GAME_GLOBS=app-x-*.scope\n")
        now += 5
        os.utime(self.conf, (now, now))
        settings = cache.get()
        self.assertTrue(settings.detect_wine_proton)
        self.assertEqual(settings.extra_game_globs, ("app-x-*.scope",))
        self.assertFalse(cache.reload().extra_game_globs == ())

    def test_environment_override_and_canonical_source(self):
        source = ROOT / "power" / "optimizulina.py"
        self.assertTrue(source.is_file())
        # Canonical source lives outside the installable package directory.
        self.assertFalse((ROOT / "power/tm2119_power/optimizulina.py").exists())
        text = source.read_text()
        self.assertIn("DEFAULT_GAME_GLOBS", text)
        old = os.environ.get(optimizulina.CONF_ENV)
        self.conf.write_text("EXTRA_GAME_GLOBS=app-env-*.scope\n")
        os.environ[optimizulina.CONF_ENV] = str(self.conf)
        try:
            settings = optimizulina.load_detection_settings()
            self.assertEqual(settings.extra_game_globs, ("app-env-*.scope",))
        finally:
            if old is None:
                os.environ.pop(optimizulina.CONF_ENV, None)
            else:
                os.environ[optimizulina.CONF_ENV] = old


if __name__ == "__main__":
    unittest.main()
