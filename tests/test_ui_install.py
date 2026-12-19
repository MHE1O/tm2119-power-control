import os
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import PolicyConfig
from tm2119_power.dbus_api import POLKIT_ACTION
from tm2119_power.system import SystemBackend


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.extension_dir = ROOT / "gnome-extension/xiaomi-power-osd@mhe10"
        self.extension_js = (self.extension_dir / "extension.js").read_text()
        self.prefs_js = (self.extension_dir / "prefs.js").read_text()
        self.metadata = (self.extension_dir / "metadata.json").read_text()

    def test_extension_exposes_show_profile_and_show_warning(self):
        self.assertIn("ShowProfile", self.extension_js)
        self.assertIn("ShowWarning", self.extension_js)
        self.assertIn("GetFocusedWindowState", self.extension_js)
        self.assertIn("_showWarning", self.extension_js)
        self.assertIn("_getFocusedWindowState", self.extension_js)
        self.assertIn("focus_window", self.extension_js)
        self.assertIn("is_fullscreen", self.extension_js)
        self.assertIn("get_pid", self.extension_js)
        self.assertIn("get_wm_class", self.extension_js)
        self.assertIn("return [false, 0, '']", self.extension_js)
        self.assertIn("dialog-warning-symbolic", self.extension_js)
        self.assertNotIn("Notifications", self.extension_js)
        self.assertNotIn("notify-send", self.extension_js)

    def test_prefs_declares_all_policy_keys_and_required_options(self):
        for key in PolicyConfig().to_dict():
            self.assertIn(key, self.prefs_js, f"prefs.js missing policy key {key}")
        for label in (
            "Automatic power policy",
            "Default profile on AC",
            "Default profile on battery",
            "Remember manual selections",
            "Performance applications",
            "Low-battery Power Saver rule",
            "Low-battery threshold",
            "60 Hz display refresh on battery",
            "Brightness cap",
            "USB autosuspend",
            "Xray timer",
            "Inhibit idle and screensaver",
            "amdgpu_dpm",
            "Disable fractional scaling during fullscreen games",
            "brief display reconfiguration",
            "restores the exact prior scale",
            "GetStatus",
            "GetPolicy",
            "SetPolicy",
            "SelectProfile",
            "fixed",
        ):
            self.assertIn(label, self.prefs_js, f"prefs.js missing {label!r}")
        self.assertIn("org.tm2119.PowerPolicy", self.prefs_js)
        self.assertNotIn("weak_adapter", self.prefs_js)
        self.assertNotIn("weak-adapter", self.prefs_js)

    def test_metadata_compatible_with_supported_shell_versions(self):
        self.assertIn("xiaomi-power-osd@mhe10", self.metadata)
        for version in ("45", "46", "47", "48", "49", "50"):
            self.assertIn(f'"{version}"', self.metadata)
        self.assertIn('"session-modes": ["user"]', self.metadata)

    def test_service_and_extension_have_no_desktop_notification_calls(self):
        for path in (ROOT / "power/tm2119_power").glob("*.py"):
            text = path.read_text()
            self.assertNotIn("notify-send", text, path)
            self.assertNotIn("Notifications.User", text, path)
        self.assertNotIn("notify-send", self.prefs_js)

    def test_js_syntax_if_runtime_available(self):
        import re
        import shutil
        import tempfile
        for candidate in (
            ROOT / "gnome-extension/xiaomi-power-osd@mhe10/extension.js",
            ROOT / "gnome-extension/xiaomi-power-osd@mhe10/prefs.js",
        ):
            text = candidate.read_text()
            self.assertEqual(text.count("{"), text.count("}"), candidate)
            self.assertEqual(text.count("("), text.count(")"), candidate)
        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for module syntax check")
        with tempfile.TemporaryDirectory() as temporary:
            prefs_text = (ROOT / "gnome-extension/xiaomi-power-osd@mhe10/prefs.js").read_text()
            prefs_text = prefs_text.replace(
                "import {ExtensionPreferences, gettext as _} from "
                "'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';",
                "class ExtensionPreferences {}\nconst _ = (s) => s;",
            )
            prefs_path = Path(temporary) / "prefs.mjs"
            prefs_path.write_text(prefs_text)
            result = subprocess.run(
                [gjs, "-m", str(prefs_path)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            ext_text = (ROOT / "gnome-extension/xiaomi-power-osd@mhe10/extension.js").read_text()
            ext_text = re.sub(
                r"import \{Extension\} from 'resource://[^']+';",
                "class Extension {}",
                ext_text,
            )
            ext_text = re.sub(
                r"import \* as Main from 'resource://[^']+';",
                "const Main = {};",
                ext_text,
            )
            ext_path = Path(temporary) / "extension.mjs"
            ext_path.write_text(ext_text)
            result = subprocess.run(
                [gjs, "-m", str(ext_path)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_prefs_source_guards_null_policy_and_entry_guidance(self):
        save_start = self.prefs_js.index("  _save(patch) {")
        entry_start = self.prefs_js.index("  _entry(group, key, title, guidance, subtitle) {")
        entry_end = self.prefs_js.index("  _buildGeneral(page) {")
        save_body = self.prefs_js[save_start:entry_start]
        self.assertIn("if (!this._policy)", save_body)
        self.assertIn("Could not save setting", save_body)
        self.assertIn("this._reload()", save_body)
        entry_body = self.prefs_js[entry_start:entry_end]
        self.assertNotIn(".set_text(", entry_body)
        self.assertIn("tooltip_text", entry_body)

    def test_prefs_behavior_without_policy_and_empty_entry(self):
        import shutil
        import tempfile
        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for prefs behavior check")
        prefs_text = self.prefs_js.replace(
            "import Adw from 'gi://Adw';",
            "class StubEntryRow {\n"
            "  constructor(props = {}) { Object.assign(this, props); this.text = ''; }\n"
            "  connect() {}\n"
            "}\n"
            "const Adw = {\n"
            "  EntryRow: StubEntryRow,\n"
            "  SwitchRow: class {},\n"
            "  SpinRow: class {},\n"
            "  ComboRow: class {},\n"
            "  Toast: class { constructor(props = {}) { Object.assign(this, props); } },\n"
            "};",
        ).replace(
            "import {ExtensionPreferences, gettext as _} from "
            "'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';",
            "class ExtensionPreferences {}\nconst _ = (s) => s;",
        )
        harness = """
import Prefs from './prefs.mjs';

const toasts = [];
let reloaded = 0;
const prefs = new Prefs();
prefs._window = {add_toast: toast => toasts.push(toast.title)};
prefs._rows = {};
prefs._loading = false;
prefs._policy = null;
prefs._reload = () => { reloaded += 1; };
prefs._save({automatic_policy: true});
if (prefs._policy !== null)
  throw new Error('policy changed while unavailable');
if (reloaded !== 1)
  throw new Error('save did not reload after null policy');
if (toasts.length !== 1 || !toasts[0].includes('Could not save setting'))
  throw new Error(`unexpected toasts: ${JSON.stringify(toasts)}`);

const added = [];
const group = {add: row => added.push(row)};
const row = prefs._entry(
  group, 'usb_autosuspend_devices', 'USB whitelist',
  'Comma-separated vendor:product IDs.',
  'Excluded IDs are never suspended.'
);
if (row.text !== '')
  throw new Error(`entry value was not empty: ${row.text}`);
if (!String(row.tooltip_text).includes('Excluded IDs are never suspended.'))
  throw new Error('entry tooltip missing description');
if (!String(row.tooltip_text).includes('Comma-separated vendor:product IDs.'))
  throw new Error('entry tooltip missing guidance');
const row2 = prefs._entry(group, 'performance_apps', 'Performance apps', 'Desktop application IDs');
if (row2.text !== '')
  throw new Error(`entry value was not empty: ${row2.text}`);
if (!String(row2.tooltip_text).includes('Desktop application IDs'))
  throw new Error('entry guidance not rendered as description');
if (added.length !== 2)
  throw new Error('entries were not added to group');
print('OK');
"""
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "prefs.mjs").write_text(prefs_text)
            (Path(temporary) / "harness.mjs").write_text(harness)
            result = subprocess.run(
                [gjs, "-m", str(Path(temporary) / "harness.mjs")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

    def test_prefs_gettext_not_evaluated_at_module_scope(self):
        import shutil
        import tempfile
        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for prefs module-scope check")
        # GNOME Shell 50's extension preferences service does not bind gettext
        # until fillPreferencesWindow(); module-scope _() calls raise at import.
        text = self.prefs_js.replace(
            "import {ExtensionPreferences, gettext as _} from "
            "'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';",
            "class ExtensionPreferences {}\n"
            "const _ = (s) => { throw new Error(`gettext at module scope: ${s}`); };",
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "prefs.mjs"
            path.write_text(text)
            result = subprocess.run(
                [gjs, "-m", str(path)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_prefs_scaling_switch_builds_default_off_row_and_saves_toggle(self):
        import shutil
        import tempfile
        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for prefs switch behavior check")
        stub_adw = (
            "class StubRow {\n"
            "  constructor(props = {}) { this.props = props; this.title = props.title || ''; this.subtitle = props.subtitle || ''; this.active = false; this._handlers = {}; }\n"
            "  connect(signal, cb) { this._handlers[signal] = cb; }\n"
            "  emit(signal) { const cb = this._handlers[signal]; if (cb) cb(); }\n"
            "}\n"
            "const Adw = {\n"
            "  EntryRow: StubRow, SwitchRow: StubRow, SpinRow: StubRow, ComboRow: StubRow,\n"
            "  Toast: class { constructor(props = {}) { Object.assign(this, props); } },\n"
            "};"
        )
        prefs_text = self.prefs_js.replace(
            "import Adw from 'gi://Adw';", stub_adw
        ).replace(
            "import {ExtensionPreferences, gettext as _} from "
            "'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';",
            "class ExtensionPreferences {}\nconst _ = (s) => s;",
        )
        harness = """
import Prefs from './prefs.mjs';
const prefs = new Prefs();
prefs._window = {add_toast: () => {}};
prefs._rows = {};
prefs._loading = false;
prefs._policy = {game_disable_fractional_scaling: false};
const saves = [];
prefs._save = patch => saves.push(patch);
const added = [];
const group = {add: row => added.push(row)};
const title = 'Disable fractional scaling during fullscreen games';
const subtitle = 'Opt-in and off by default; applies on AC and battery ... brief display reconfiguration ... restores the exact prior scale';
const row = prefs._switch(group, 'game_disable_fractional_scaling', title, subtitle);
if (row._tm2119Default !== false) throw new Error('scaling switch default is not off');
if (prefs._rows.game_disable_fractional_scaling !== row) throw new Error('switch row not registered');
if (added[0] !== row) throw new Error('switch row not added to group');
if (row.title !== title || !row.subtitle.includes('brief display reconfiguration') || !row.subtitle.includes('AC and battery'))
  throw new Error('scaling switch title/subtitle mismatch');
prefs._applyPolicyToRows();
if (row.active !== false) throw new Error('row not default-off from policy');
prefs._policy = {game_disable_fractional_scaling: true};
prefs._applyPolicyToRows();
if (row.active !== true) throw new Error('row not enabled from policy');
row.active = false;
row.emit('notify::active');
if (saves.length !== 1 || saves[0].game_disable_fractional_scaling !== false)
  throw new Error(`unexpected toggle save: ${JSON.stringify(saves)}`);
print('OK');
"""
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "prefs.mjs").write_text(prefs_text)
            (Path(temporary) / "harness.mjs").write_text(harness)
            result = subprocess.run(
                [gjs, "-m", str(Path(temporary) / "harness.mjs")],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

class IntegrationFilesTests(unittest.TestCase):
    def test_dbus_policy_and_polkit_files(self):
        dbus_conf = ROOT / "systemd/org.tm2119.PowerPolicy.conf"
        action_file = ROOT / "systemd/org.tm2119.power-policy.policy"
        rule_template = ROOT / "systemd/50-tm2119-power-policy.rules.in"
        for path in (dbus_conf, action_file, rule_template):
            self.assertTrue(path.is_file(), path)
        ET.parse(dbus_conf)
        tree = ET.parse(action_file)
        actions = tree.getroot().findall("action")
        self.assertEqual(actions[0].attrib["id"], POLKIT_ACTION)
        for key in ("allow_any", "allow_inactive", "allow_active"):
            self.assertEqual(tree.getroot().find(f".//{key}").text, "no")
        self.assertIn("org.tm2119.PowerPolicy", dbus_conf.read_text())
        rule = rule_template.read_text()
        self.assertIn("@DESKTOP_USER@", rule)
        self.assertIn(POLKIT_ACTION, rule)

    def test_install_script_order_and_wiring(self):
        script = (ROOT / "install.sh").read_text()
        migration = script.index("tm2119_power.migration install")
        self.assertLess(
            script.index("install_runtime_dependencies"), migration
        )
        self.assertLess(
            script.index("systemctl restart power-profiles-daemon.service"),
            migration,
        )
        self.assertLess(
            script.index("try-reload-or-restart dbus-broker.service"), migration
        )
        self.assertLess(
            migration, script.index("scripts/install-power-osd.sh")
        )
        self.assertLess(
            script.index("scripts/install-power-osd.sh"),
            script.rindex("systemctl restart tm2119-power-profile.service"),
        )
        for needle in (
            "org.tm2119.PowerPolicy.conf",
            "/etc/dbus-1/system.d",
            "org.tm2119.power-policy.policy",
            "/usr/share/polkit-1/actions",
            "50-tm2119-power-policy.rules",
            "/etc/polkit-1/rules.d",
            "@DESKTOP_USER@",
            "desktop-user",
            "build-install-power-profiles-daemon.sh",
            "scripts/provision-fixed-radv.sh",
            "scripts/tm2119-cu-fix.sh",
            "power/tm2119_power/*.py",
            "power/optimizulina.py",
            "tm2119-runtime.dsl",
            "acpi_call",
            "org.tm2119.PowerPolicy",
        ):
            self.assertIn(needle, script)
        osd_script = (ROOT / "scripts/install-power-osd.sh").read_text()
        self.assertIn("gnome-extensions enable \"$UUID\"", osd_script)
        self.assertIn("cp -a", osd_script)

    def test_uninstall_script_order_and_cleanup(self):
        script = (ROOT / "uninstall.sh").read_text()
        self.assertIn("tm2119-cu-fix restore", script)
        self.assertIn("systemctl stop tm2119-power-profile.service", script)
        self.assertIn("tm2119_power.migration", script)
        self.assertIn("MIGRATION_ARGS=(uninstall", script)
        self.assertLess(
            script.index("tm2119-cu-fix restore"),
            script.index("tm2119_power.migration"),
        )
        self.assertLess(
            script.index("systemctl stop tm2119-power-profile.service"),
            script.index("tm2119_power.migration"),
        )
        self.assertLess(
            script.index("tm2119_power.migration"),
            script.index('rm -rf "$POLICY_DIR"'),
        )
        for needle in (
            "/etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf",
            "/usr/share/polkit-1/actions/org.tm2119.power-policy.policy",
            "/etc/polkit-1/rules.d/50-tm2119-power-policy.rules",
            "/etc/systemd/system/xray-failover.timer.d/50-tm2119-battery.conf",
            "/run/tm2119-power",
            "/etc/modules-load.d/tm2119-power.conf",
            "/usr/local/bin/tm2119-power-profile",
            "systemctl restart power-profiles-daemon.service",
            "gnome-extensions disable",
        ):
            self.assertIn(needle, script)

    def test_ppd_patch_restrictions_and_radv_wiring_regression(self):
        patch = (ROOT / "patches/power-profiles-daemon-tm2119.patch").read_text()
        self.assertIn("-  ppd_driver_platform_profile_get_type,", patch)
        self.assertIn("platform_profile driver targets unsupported firmware paths", patch)
        self.assertIn("skip it instead", patch)
        self.assertNotIn("global_cpb_disabled", patch)
        service = (ROOT / "systemd/tm2119-power-profile.service").read_text()
        install = (ROOT / "install.sh").read_text()
        self.assertIn("After=power-profiles-daemon.service", service)
        self.assertIn("WantedBy=graphical.target", service)
        self.assertNotIn("WantedBy=multi-user.target", service)
        self.assertIn("ExecStartPre=/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertIn("scripts/provision-fixed-radv.sh", install)
        self.assertIn("scripts/tm2119-cu-fix.sh", install)
        self.assertNotIn("build-install-radv-rembrandt.sh", install)
        self.assertNotIn("tm2119-cu-fix restore", install)

    def test_runtime_is_event_driven_with_signal_handlers(self):
        runtime = (ROOT / "power/tm2119_power/daemon_runtime.py").read_text()
        self.assertIn("ReconcileCoalescer", runtime)
        self.assertIn("GLib.idle_add", runtime)
        self.assertIn("GLib.unix_signal_add", runtime)
        self.assertIn("signal.SIGTERM", runtime)
        self.assertIn("signal.SIGINT", runtime)
        self.assertIn("PropertiesChanged", runtime)
        self.assertIn("NameOwnerChanged", runtime)
        self.assertIn("ec_poll_interval_seconds", runtime)
        self.assertNotIn("select.select", runtime)
        system = (ROOT / "power/tm2119_power/system.py").read_text()
        self.assertNotIn("select.select", system)
        self.assertNotIn("time.sleep(poll_interval)", system)


class OsdMethodTests(unittest.TestCase):
    def test_show_warning_calls_extension_showwarning_only(self):
        backend = SystemBackend()
        with patch("tm2119_power.system.glob.glob", return_value=["/run/user/1000/bus"]), \
             patch("tm2119_power.system.subprocess.run") as run:
            backend.show_warning("Low battery", "Battery at 20%")
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertIn("org.tm2119.PowerProfile.ShowWarning", command)
        self.assertIn("Low battery", command)
        self.assertIn("Battery at 20%", command)
        self.assertFalse(any("notify-send" in arg for arg in command))

    def test_show_warning_failure_is_logged_without_desktop_notification(self):
        backend = SystemBackend()
        with patch("tm2119_power.system.glob.glob", return_value=["/run/user/1000/bus"]), \
             patch("tm2119_power.system.subprocess.run",
                   side_effect=subprocess.CalledProcessError(1, ["gdbus"])):
            with self.assertLogs("tm2119-power", level="WARNING") as captured:
                backend.show_warning("Low battery", "body")
        self.assertIn("ShowWarning", "\n".join(captured.output))

    def test_select_profile_falls_back_to_ppd_when_daemon_absent(self):
        backend = SystemBackend()
        backend.set_gnome_profile = lambda profile: backend.__dict__.setdefault("selected", profile)
        with patch("dbus.SystemBus") as bus_type:
            bus_type.return_value.name_has_owner.return_value = False
            source = backend.select_profile("balanced")
        self.assertEqual(source, "ppd")
        self.assertEqual(backend.selected, "balanced")


if __name__ == "__main__":
    unittest.main()
