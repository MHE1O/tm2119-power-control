import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import PolicyConfig, PolicyConfigError, validate_policy_values


class RuntimeDependencyTests(unittest.TestCase):
    def test_python_dbus_and_glib_modules_import(self):
        try:
            import dbus  # noqa: F401
            import gi  # noqa: F401
            from gi.repository import GLib  # noqa: F401
        except ImportError as error:
            self.skipTest(f"runtime dependency missing: {error}")
    def test_common_sh_declares_python_dbus_and_glib_dependencies(self):
        script = ROOT / "scripts/common.sh"
        result = subprocess.run(
            ["bash", "-n", str(script)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = script.read_text()
        for package in (
            "python-dbus",
            "python-gobject",
            "python3-dbus",
            "python3-gobject",
            "python3-gi",
        ):
            self.assertIn(package, text)


class WeakAdapterRemovalTests(unittest.TestCase):
    def test_no_weak_adapter_config_key_or_status_path(self):
        with self.assertRaises(PolicyConfigError):
            PolicyConfig().updated({"weak_adapter_protection": True})
        with self.assertRaises(PolicyConfigError):
            validate_policy_values({"weak_adapter_protection": False}, partial=True)
        config_text = PolicyConfig().to_dict()
        self.assertFalse(any("weak" in key for key in config_text))
        power_dir = ROOT / "power"
        for path in power_dir.rglob("*.py"):
            if path.name == "migration.py":
                # The migration helper reports the removed old GSettings key
                # but must not migrate or activate it.
                migration_text = path.read_text()
                self.assertNotIn("weak_adapter_protection", migration_text)
                continue
            text = path.read_text()
            self.assertNotIn("weak_adapter", text)
            self.assertNotIn("weak-adapter", text)
        extension_text = (ROOT / "gnome-extension/xiaomi-power-osd@mhe10/extension.js").read_text()
        self.assertNotIn("weak-adapter", extension_text)
        prefs_text = (ROOT / "gnome-extension/xiaomi-power-osd@mhe10/prefs.js").read_text()
        self.assertNotIn("weak-adapter", prefs_text)


if __name__ == "__main__":
    unittest.main()
