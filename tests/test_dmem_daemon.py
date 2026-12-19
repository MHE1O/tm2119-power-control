import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "dmem-priority"
REGION = "drm/0000:03:00.0/vram"


class DmemFixture:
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
        self.conf = self.root / "etc/dmem-priority.conf"
        self.conf.parent.mkdir(parents=True)
        self.conf.write_text(
            "PROTECT_MIB=1536\nEXTRA_GAME_GLOBS=\nDETECT_WINE_PROTON=1\n"
        )
        self.chain = [self.cgroup]
        current = self.cgroup
        for part in (
            "user.slice",
            "user-1000.slice",
            "user@1000.service",
            "session.slice",
        ):
            current = current / part
            current.mkdir(parents=True, exist_ok=True)
            (current / "cgroup.subtree_control").write_text("")
            self.chain.append(current)
        (self.cgroup / "cgroup.subtree_control").write_text("")
        (self.app_slice / "cgroup.subtree_control").write_text("")
        self.chain.append(self.app_slice)
        self.module = self._load()

    def _load(self):
        # Use the repository source via an explicit path, never the live copy.
        from importlib.machinery import SourceFileLoader
        name = f"dmem_daemon_test_{id(self)}"
        loader = SourceFileLoader(name, str(COMPONENT / "dmem-priority"))
        spec = importlib.util.spec_from_loader(name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        module.OPTIMIZULINA_PATH = str(ROOT / "power" / "optimizulina.py")
        module.CONF = str(self.conf)
        module.CGROUP_ROOT = str(self.cgroup)
        module.BASE = str(self.cgroup)
        module.PROC_ROOT = str(self.proc)
        module.APP_SLICE = str(self.app_slice)
        module.CHAIN = [str(path) for path in self.chain]
        return module

    def cleanup(self):
        self.temp.cleanup()

    def scope(self, name, pids=(), min_value=0, low_value=0):
        path = self.app_slice / name
        path.mkdir()
        (path / "cgroup.procs").write_text("".join(f"{pid}\n" for pid in pids))
        # The kernel exposes dmem.min/dmem.low once the controller is enabled;
        # the default value for our region is 0 (disabled).
        if min_value is not None:
            (path / "dmem.min").write_text(f"{REGION} {min_value}\n")
        if low_value is not None:
            (path / "dmem.low").write_text(f"{REGION} {low_value}\n")
        return path

    def process(self, pid, comm, cmdline=(), environ=None):
        path = self.proc / str(pid)
        path.mkdir(parents=True, exist_ok=True)
        (path / "comm").write_text(comm + "\n")
        raw = b"\0".join(arg.encode() for arg in cmdline) + (b"\0" if cmdline else b"")
        (path / "cmdline").write_bytes(raw)
        env_items = [f"{key}={value}".encode() for key, value in (environ or {}).items()]
        (path / "environ").write_bytes(b"\0".join(env_items) + (b"\0" if env_items else b""))
        (path / "cgroup").write_text(
            f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{self.current_scope}\n"
        )
        self.current_scope = "app-gnome-other-1.scope"

    def run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            summary = self.module.reconcile_once()
        return summary, out.getvalue()

    @staticmethod
    def region_value(scope_path, name="dmem.min"):
        path = scope_path / name
        if not path.exists():
            return None
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == REGION:
                return int(parts[1])
        return None


class DmemDetectionAndProtectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = DmemFixture()

    def tearDown(self):
        self.fixture.cleanup()

    def test_protects_unified_game_scopes_and_skips_helpers(self):
        f = self.fixture
        f.current_scope = "app-steam-app362890-1.scope"
        f.process(101, "game.exe", ["/game/game.exe"])
        steam = f.scope("app-steam-app362890-1.scope", [101])
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(102, "lutris", ["/usr/bin/lutris"])
        lutris = f.scope("app-gnome-lutris-1.scope", [102])
        f.current_scope = "app-gnome-mygame-1.scope"
        f.process(103, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        wine = f.scope("app-gnome-mygame-1.scope", [103])
        f.current_scope = "app-gnome-steam-1.scope"
        f.process(104, "protonfixes", ["/opt/protonfixes/run.py"])
        f.process(105, "steamwebhelper", ["/steamwebhelper"])
        helpers = f.scope("app-gnome-steam-1.scope", [104, 105])
        f.current_scope = "app-gnome-dsh-1.scope"
        f.process(106, "dsh", ["/opt/dsh/dsh"])
        dsh = f.scope("app-gnome-dsh-1.scope", [106])
        summary, output = f.run()
        for scope in (steam, lutris, wine):
            self.assertEqual(f.region_value(scope, "dmem.min"), 1610612736)
            self.assertEqual(f.region_value(scope, "dmem.low"), 1610612736)
        for scope in (helpers, dsh):
            self.assertEqual(f.region_value(scope, "dmem.min"), 0)
            self.assertEqual(f.region_value(scope, "dmem.low"), 0)
        self.assertEqual(len(summary["protected"]), 3)
        self.assertIn("set ", output)

    def test_clears_scope_that_leaves_game_set(self):
        f = self.fixture
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(201, "lutris", ["/usr/bin/lutris"])
        scope = f.scope("app-gnome-lutris-1.scope", [201])
        f.run()
        self.assertEqual(f.region_value(scope), 1610612736)
        # Process exits: scope remains in app.slice but is no longer a game.
        (scope / "cgroup.procs").write_text("")
        summary, output = f.run()
        self.assertEqual(f.region_value(scope, "dmem.min"), 0)
        self.assertEqual(f.region_value(scope, "dmem.low"), 0)
        self.assertEqual(summary["cleared"], [str(scope)])
        self.assertIn("cleared", output.lower())
        # Idempotent next pass does not rewrite or log again.
        summary2, output2 = f.run()
        self.assertEqual(summary2["cleared"], [])
        self.assertNotIn("cleared stale", output2)

    def test_startup_reconciles_stale_protection(self):
        f = self.fixture
        f.current_scope = "app-gnome-dsh-1.scope"
        f.process(301, "dsh", ["/opt/dsh/dsh"])
        stale = f.scope(
            "app-gnome-dsh-1.scope", [301], min_value=1610612736, low_value=1610612736
        )
        f.current_scope = "app-gnome-steam-1.scope"
        f.process(302, "protonfixes", ["/opt/protonfixes/run.py"])
        stale_steam = f.scope(
            "app-gnome-steam-1.scope", [302], min_value=1610612736, low_value=1610612736
        )
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(303, "lutris", ["/usr/bin/lutris"])
        game = f.scope("app-gnome-lutris-1.scope", [303])
        summary, output = f.run()
        self.assertEqual(f.region_value(stale, "dmem.min"), 0)
        self.assertEqual(f.region_value(stale, "dmem.low"), 0)
        self.assertEqual(f.region_value(stale_steam, "dmem.min"), 0)
        self.assertEqual(f.region_value(stale_steam, "dmem.low"), 0)
        self.assertEqual(f.region_value(game), 1610612736)
        self.assertEqual(set(summary["cleared"]), {str(stale), str(stale_steam)})
        self.assertIn("cleared stale game protection", output)

    def test_existing_other_regions_are_preserved(self):
        f = self.fixture
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(401, "lutris", ["/usr/bin/lutris"])
        scope = f.scope("app-gnome-lutris-1.scope", [401])
        (scope / "dmem.min").write_text("drm/other-region 123\n")
        f.run()
        text = (scope / "dmem.min").read_text()
        self.assertIn("drm/other-region 123", text)
        self.assertIn(f"{REGION} 1610612736", text)
        (scope / "cgroup.procs").write_text("")
        f.run()
        text = (scope / "dmem.min").read_text()
        self.assertIn("drm/other-region 123", text)
        self.assertIn(f"{REGION} 0", text)

    def test_config_reload_updates_protection_and_detection(self):
        f = self.fixture
        f.current_scope = "app-gnome-mygame-1.scope"
        f.process(501, "mygame", ["/opt/mygame"])
        scope = f.scope("app-gnome-mygame-1.scope", [501])
        f.current_scope = "app-gnome-wineapp-1.scope"
        f.process(502, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        wine = f.scope("app-gnome-wineapp-1.scope", [502])
        summary, _ = f.run()
        self.assertEqual(summary["protected"], [str(wine)])
        self.assertEqual(f.region_value(scope, "dmem.min"), 0)
        # Reload: extra glob adds mygame, DETECT_WINE_PROTON=0 removes wine, PROTECT_MIB=1024.
        time.sleep(0.01)
        f.conf.write_text(
            "PROTECT_MIB=1024\n"
            "EXTRA_GAME_GLOBS=\"app-gnome-mygame-*.scope\"\n"
            "DETECT_WINE_PROTON=0\n"
        )
        stamp = time.time() + 5
        os.utime(f.conf, (stamp, stamp))
        summary, _ = f.run()
        self.assertEqual(f.region_value(scope, "dmem.min"), 1024 * 1024 * 1024)
        self.assertEqual(f.region_value(scope, "dmem.low"), 1024 * 1024 * 1024)
        self.assertEqual(f.region_value(wine, "dmem.min"), 0)
        self.assertEqual(f.region_value(wine, "dmem.low"), 0)
        self.assertEqual(summary["protected"], [str(scope)])

    def test_ensure_dmem_enables_chain_once(self):
        f = self.fixture
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            f.module.ensure_dmem()
            f.module.ensure_dmem()
        for path in f.chain:
            self.assertEqual(
                (Path(path) / "cgroup.subtree_control").read_text(), "+dmem"
            )
        self.assertEqual(out.getvalue().count("enabled +dmem"), len(f.chain))

    def test_dmem_and_power_detector_use_same_game_set(self):
        f = self.fixture
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(701, "lutris", ["/usr/bin/lutris"])
        f.scope("app-gnome-lutris-1.scope", [701])
        f.current_scope = "app-gnome-steam-1.scope"
        f.process(702, "game.exe", ["/game/game.exe"], {"SteamAppId": "730"})
        f.scope("app-gnome-steam-1.scope", [702])
        f.current_scope = "app-gnome-mygame-1.scope"
        f.process(703, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        f.scope("app-gnome-mygame-1.scope", [703])
        f.current_scope = "app-gnome-dsh-1.scope"
        f.process(704, "dsh", ["/opt/dsh/dsh"])
        f.scope("app-gnome-dsh-1.scope", [704])
        direct = f.module.load_optimizulina().detect_games(
            f.module.CGROUP_ROOT,
            f.module.PROC_ROOT,
            settings=f.module.detection_settings(),
            app_slice_dirs=[f.module.APP_SLICE],
        )
        dmem_scopes = f.module.detect_game_scopes()
        self.assertEqual(dmem_scopes, set(direct.scope_paths))
        self.assertEqual(
            dmem_scopes,
            {
                str(f.app_slice / "app-gnome-lutris-1.scope"),
                str(f.app_slice / "app-gnome-steam-1.scope"),
                str(f.app_slice / "app-gnome-mygame-1.scope"),
            },
        )
        self.assertNotIn(str(f.app_slice / "app-gnome-dsh-1.scope"), dmem_scopes)

    def test_power_unified_scanner_matches_dmem_game_scope_set(self):
        f = self.fixture
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(711, "lutris", ["/usr/bin/lutris"])
        f.scope("app-gnome-lutris-1.scope", [711])
        f.current_scope = "app-gnome-steam-1.scope"
        f.process(712, "game.exe", ["/game/game.exe"], {"SteamAppId": "730"})
        f.scope("app-gnome-steam-1.scope", [712])
        f.current_scope = "app-gnome-mygame-1.scope"
        f.process(713, "wine64-preloader", ["/usr/bin/wine64-preloader"])
        f.scope("app-gnome-mygame-1.scope", [713])
        # A helper-only Lutris scope with an inherited Steam marker is not a
        # game for either dmem or the power daemon's unified scanner.
        f.current_scope = "app-gnome-lutris-2.scope"
        f.process(
            714,
            "lutris-wrapper",
            ["/usr/bin/lutris-wrapper"],
            {"SteamAppId": "999"},
        )
        f.scope("app-gnome-lutris-2.scope", [714])
        f.current_scope = "app-gnome-dsh-1.scope"
        f.process(715, "dsh", ["/opt/dsh/dsh"])
        f.scope("app-gnome-dsh-1.scope", [715])

        power_dir = str(ROOT / "power")
        if power_dir not in sys.path:
            sys.path.insert(0, power_dir)
        from tm2119_power.activity import UnifiedGameScanner

        dmem_scopes = f.module.detect_game_scopes()
        result = UnifiedGameScanner(
            f.cgroup, f.proc, settings_path=f.conf
        ).scan()
        power_scopes = {str(f.app_slice / scope) for scope in result.scopes}
        self.assertTrue(result.active)
        self.assertEqual(power_scopes, dmem_scopes)
        self.assertEqual(
            power_scopes,
            {
                str(f.app_slice / "app-gnome-lutris-1.scope"),
                str(f.app_slice / "app-gnome-steam-1.scope"),
                str(f.app_slice / "app-gnome-mygame-1.scope"),
            },
        )
        self.assertNotIn(
            str(f.app_slice / "app-gnome-lutris-2.scope"), power_scopes
        )
        self.assertEqual(result.app_ids, ("730",))
        self.assertNotIn("999", result.app_ids)

    def test_detector_load_failure_does_not_clear_protection(self):
        f = self.fixture
        f.current_scope = "app-gnome-lutris-1.scope"
        f.process(601, "lutris", ["/usr/bin/lutris"])
        scope = f.scope(
            "app-gnome-lutris-1.scope", [601], min_value=1610612736, low_value=1610612736
        )
        f.module.OPTIMIZULINA_PATH = str(f.root / "missing_optimizulina.py")
        with self.assertRaises(RuntimeError):
            f.run()
        self.assertEqual(f.region_value(scope, "dmem.min"), 1610612736)


if __name__ == "__main__":
    unittest.main()
