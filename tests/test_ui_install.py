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
        self.assertIn("GetUiVersion", self.extension_js)
        self.assertIn("UI_VERSION = '2'", self.extension_js)
        self.assertIn("_showWarning", self.extension_js)
        self.assertIn("_getFocusedWindowState", self.extension_js)
        self.assertIn("focus_window", self.extension_js)
        self.assertIn("is_fullscreen", self.extension_js)
        self.assertIn("get_pid", self.extension_js)
        self.assertIn("get_wm_class", self.extension_js)
        self.assertIn("return [false, 0, '']", self.extension_js)
        self.assertIn("dialog-warning-symbolic", self.extension_js)
        self.assertIn("Tm2119PowerIndicator", self.extension_js)
        self.assertIn("this.disable();", self.extension_js)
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
            "Appearance",
            "Panel box",
            "Position in box",
        ):
            self.assertIn(label, self.prefs_js, f"prefs.js missing {label!r}")
        self.assertIn("org.tm2119.PowerPolicy", self.prefs_js)
        self.assertNotIn("weak_adapter", self.prefs_js)
        self.assertNotIn("weak-adapter", self.prefs_js)

    def test_metadata_compatible_with_supported_shell_versions(self):
        self.assertIn("xiaomi-power-osd@mhe10", self.metadata)
        self.assertIn(
            '"settings-schema": "org.gnome.shell.extensions.xiaomi-power-osd"',
            self.metadata,
        )
        self.assertIn("top-bar power indicator", self.metadata)
        for version in ("45", "46", "47", "48", "49", "50"):
            self.assertIn(f'"{version}"', self.metadata)
        self.assertIn('"session-modes": ["user"]', self.metadata)

    def test_service_and_extension_have_no_desktop_notification_calls(self):
        for path in (ROOT / "power/tm2119_power").glob("*.py"):
            text = path.read_text()
            self.assertNotIn("notify-send", text, path)
            self.assertNotIn("Notifications.User", text, path)
        extension_js_files = sorted(self.extension_dir.glob("*.js"))
        self.assertEqual(
            {path.name for path in extension_js_files},
            {"extension.js", "indicator.js", "prefs.js"},
        )
        for path in extension_js_files:
            text = path.read_text()
            self.assertNotIn("notify-send", text, path)
            self.assertNotIn("Main.notify", text, path)
            self.assertNotIn("gdctl", text, path)
            self.assertNotIn("monitors.xml", text, path)
            self.assertNotIn("org.gnome.mutter", text, path)

    def test_extension_schema_declares_placement_and_compiles(self):
        import shutil
        import tempfile

        schema_path = (
            self.extension_dir
            / "schemas"
            / "org.gnome.shell.extensions.xiaomi-power-osd.gschema.xml"
        )
        self.assertTrue(schema_path.is_file(), schema_path)
        root = ET.parse(schema_path).getroot()
        schema = root.find("schema")
        self.assertIsNotNone(schema)
        self.assertEqual(
            schema.attrib["id"],
            "org.gnome.shell.extensions.xiaomi-power-osd",
        )
        self.assertEqual(
            schema.attrib["path"],
            "/org/gnome/shell/extensions/xiaomi-power-osd/",
        )
        enum = root.find("enum")
        self.assertEqual(
            enum.attrib["id"],
            "org.gnome.shell.extensions.xiaomi-power-osd.panel-box",
        )
        self.assertEqual(
            {value.attrib["nick"]: value.attrib["value"]
             for value in enum.findall("value")},
            {"left": "0", "center": "1", "right": "2"},
        )
        keys = {key.attrib["name"]: key for key in schema.findall("key")}
        self.assertEqual(
            keys["panel-box"].attrib["enum"],
            "org.gnome.shell.extensions.xiaomi-power-osd.panel-box",
        )
        self.assertEqual(keys["panel-box"].find("default").text, "'right'")
        self.assertEqual(keys["panel-position"].attrib["type"], "i")
        self.assertEqual(keys["panel-position"].find("default").text, "0")
        self.assertEqual(
            keys["panel-position"].find("range").attrib,
            {"min": "0", "max": "50"},
        )
        compiler = shutil.which("glib-compile-schemas")
        if not compiler:
            self.skipTest("glib-compile-schemas not available")
        with tempfile.TemporaryDirectory() as temporary:
            schemas = Path(temporary) / "schemas"
            schemas.mkdir()
            shutil.copy(schema_path, schemas / schema_path.name)
            result = subprocess.run(
                [compiler, "--strict", str(schemas)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((schemas / "gschemas.compiled").is_file())

    def test_stylesheet_is_scoped_and_has_no_notification_styling(self):
        stylesheet_path = self.extension_dir / "stylesheet.css"
        self.assertTrue(stylesheet_path.is_file(), stylesheet_path)
        stylesheet = stylesheet_path.read_text()
        self.assertIn(".tm2119-power-pill", stylesheet)
        self.assertIn(".tm2119-power-action-btn", stylesheet)
        self.assertNotIn("notif", stylesheet.lower())

    def test_common_sh_installs_glib_compile_schemas_provider(self):
        common = (ROOT / "scripts/common.sh").read_text()
        start = common.index("install_runtime_dependencies() {")
        end = common.index("verify_kernel_headers() {")
        runtime = common[start:end]
        self.assertIn('            pacman -S --needed --noconfirm', runtime)
        self.assertIn("glib2", runtime)
        self.assertIn("libglib2.0-bin", runtime)

    def test_js_syntax_if_runtime_available(self):
        import re
        import shutil
        import tempfile
        for candidate in (
            ROOT / "gnome-extension/xiaomi-power-osd@mhe10/extension.js",
            ROOT / "gnome-extension/xiaomi-power-osd@mhe10/indicator.js",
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
            ext_text = re.sub(
                r"import \{Tm2119PowerIndicator\} from '\./indicator\.js';",
                "class Tm2119PowerIndicator {}",
                ext_text,
            )
            ext_path = Path(temporary) / "extension.mjs"
            ext_path.write_text(ext_text)
            result = subprocess.run(
                [gjs, "-m", str(ext_path)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            indicator_text = (
                ROOT / "gnome-extension/xiaomi-power-osd@mhe10/indicator.js"
            ).read_text()
            indicator_text = re.sub(
                r"import \w+ from 'gi://[^']+';",
                lambda match: f"const {match.group(0).split()[1]} = {{}};",
                indicator_text,
            )
            indicator_text = re.sub(
                r"import \* as (\w+) from 'resource://[^']+';",
                r"const \1 = {};",
                indicator_text,
            )
            indicator_path = Path(temporary) / "indicator.mjs"
            indicator_path.write_text(indicator_text)
            result = subprocess.run(
                [gjs, "-m", str(indicator_path)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_indicator_popup_placement_and_pending_behavior(self):
        import shutil
        import tempfile

        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for indicator behavior check")
        indicator_text = (self.extension_dir / "indicator.js").read_text()
        indicator_text = indicator_text.replace(
            "import Clutter from 'gi://Clutter';\n"
            "import Gio from 'gi://Gio';\n"
            "import GLib from 'gi://GLib';\n"
            "import Pango from 'gi://Pango';\n"
            "import St from 'gi://St';\n"
            "\n"
            "import * as Main from 'resource:///org/gnome/shell/ui/main.js';\n"
            "import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';\n"
            "import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';",
            "import {Clutter, Gio, GLib, Main, Pango, PanelMenu, PopupMenu, St} "
            "from './stubs.mjs';",
        )
        stubs = r"""
export const state = {
  timers: [],
  removed: [],
  panelAdds: [],
  panelAddFailuresRemaining: 0,
  dbusCalls: [],
  deferred: [],
  defer: {},
  responses: {},
  prefOpened: 0,
};

let nextTimerId = 1;
function addTimer(seconds, interval, callback) {
  const timer = {
    id: nextTimerId++,
    seconds,
    interval,
    callback,
    removed: false,
    fired: false,
  };
  state.timers.push(timer);
  return timer.id;
}

export const Clutter = {
  ActorAlign: {START: 0, CENTER: 1, END: 2, FILL: 3},
};

export const Pango = {
  EllipsizeMode: {NONE: 0, START: 1, MIDDLE: 2, END: 3},
  WrapMode: {WORD: 0, CHAR: 1, WORD_CHAR: 2},
};

class Widget {
  constructor(props = {}) {
    Object.assign(this, {
      visible: true,
      reactive: true,
      sensitive: true,
      can_focus: true,
      style_class: '',
      x_expand: false,
      opacity: 255,
    }, props);
    this.children = [];
    this._handlers = {};
    this.clutter_text = {ellipsize: 0, line_wrap: false, line_wrap_mode: 0};
  }
  add_child(child) { this.children.push(child); return child; }
  set_child(child) { this.children = [child]; this.child = child; return child; }
  insert_child_at_index(child, index) {
    this.children.splice(index, 0, child);
    return child;
  }
  set_width(width) { this.width = width; }
  add_style_class_name(name) {
    this.style_class = `${this.style_class} ${name}`.trim();
  }
  connect(signal, callback) {
    (this._handlers[signal] ||= []).push(callback);
    return 1;
  }
  emit(signal, ...args) {
    for (const callback of this._handlers[signal] || [])
      callback(this, ...args);
  }
  destroy() {
    this.destroyed = true;
    this.emit('destroy');
  }
}

export const St = {
  BoxLayout: class extends Widget {
    constructor(props = {}) {
      super(props);
      this.vertical = Boolean(props.vertical);
    }
  },
  Label: class extends Widget {
    constructor(props = {}) {
      super(props);
      this.text = props.text ?? '';
    }
  },
  Icon: class extends Widget {
    constructor(props = {}) {
      super(props);
      this.gicon = props.gicon;
    }
  },
  Button: class extends Widget {
    constructor(props = {}) {
      super(props);
      this.child = null;
    }
  },
};

function makeMenu() {
  const menu = new Widget();
  menu.box = new Widget();
  menu.items = [];
  menu.removeAll = () => {
    menu.items = [];
    menu.box.children = [];
  };
  menu.addMenuItem = item => {
    menu.items.push(item);
    menu.box.add_child(item);
    return item;
  };
  menu.close = () => {
    menu.closedCount = (menu.closedCount || 0) + 1;
    menu.emit('open-state-changed', false);
  };
  return menu;
}

export const PanelMenu = {
  Button: class extends St.Button {
    constructor(menuAlignment, nameText, dontCreateMenu) {
      super({});
      this.menuAlignment = menuAlignment;
      this.nameText = nameText;
      this.dontCreateMenu = dontCreateMenu;
      this.menu = makeMenu();
    }
  },
};

class PopupBaseMenuItem extends Widget {
  constructor(params = {}) {
    super(params);
    this.reactive = params.reactive ?? true;
    this.can_focus = params.can_focus ?? true;
  }
}

class PopupMenuItem extends PopupBaseMenuItem {
  constructor(text = '', params = {}) {
    super(params);
    this.label = new St.Label({text});
  }
}

class PopupSubMenuMenuItem extends PopupBaseMenuItem {
  constructor(text = '', expandable = true) {
    super({});
    this.label = new St.Label({text});
    this.menu = makeMenu();
    this.expanded = expandable;
  }
}

class PopupSwitchMenuItem extends PopupBaseMenuItem {
  constructor(text = '', active = false, params = {}) {
    super(params);
    this.label = new St.Label({text});
    this._state = Boolean(active);
  }
  get state() { return this._state; }
  setToggleState(value) { this._state = Boolean(value); }
  toggle() {
    if (!this.sensitive || !this.reactive)
      return;
    this._state = !this._state;
    this.emit('toggled', this._state);
  }
}

class PopupSeparatorMenuItem extends PopupBaseMenuItem {}

export const PopupMenu = {
  PopupBaseMenuItem,
  PopupMenuItem,
  PopupSubMenuMenuItem,
  PopupSwitchMenuItem,
  PopupSeparatorMenuItem,
};

export const Gio = {
  ThemedIcon: class {
    constructor(props = {}) { Object.assign(this, props); }
  },
  Cancellable: class {
    constructor() { this._cancelled = false; }
    cancel() { this._cancelled = true; }
    is_cancelled() { return this._cancelled; }
  },
  DBusCallFlags: {NONE: 0},
  DBus: {
    system: {
      call(bus, path, iface, method, params, replyType, flags, timeout,
        cancellable, callback) {
        const record = {
          bus,
          path,
          iface,
          method,
          payload: params && typeof params.deepUnpack === 'function'
            ? params.deepUnpack()
            : params,
          timeout,
          cancellable,
        };
        state.dbusCalls.push(record);
        const deliver = value => {
          const connection = {
            call_finish() {
              if (value instanceof Error)
                throw value;
              if (typeof value === 'function')
                return {deepUnpack: () => value(record)};
              return {deepUnpack: () => value ?? []};
            },
          };
          callback(connection, {});
        };
        if (state.defer[method])
          state.deferred.push({record, deliver});
        else
          deliver(state.responses[method]);
      },
    },
  },
};

export const GLib = {
  Variant: class {
    constructor(signature, value) {
      this.signature = signature;
      this.value = value;
    }
    deepUnpack() { return this.value; }
  },
  VariantType: class {
    constructor(type) { this.type = type; }
  },
  PRIORITY_DEFAULT: 0,
  SOURCE_REMOVE: false,
  SOURCE_CONTINUE: true,
  timeout_add(_priority, interval, callback) {
    return addTimer(false, interval, callback);
  },
  timeout_add_seconds(_priority, seconds, callback) {
    return addTimer(true, seconds * 1000, callback);
  },
  source_remove(id) {
    const timer = state.timers.find(candidate => candidate.id === id);
    if (timer)
      timer.removed = true;
    state.removed.push(id);
    return true;
  },
};

export const Main = {
  panel: {
    statusArea: {},
    addToStatusArea(uuid, button, position, box) {
      if (state.panelAddFailuresRemaining > 0) {
        state.panelAddFailuresRemaining -= 1;
        throw new Error('panel add failed');
      }
      if (Main.panel.statusArea[uuid])
        throw new Error('role already exists');
      state.panelAdds.push({uuid, button, position, box});
      Main.panel.statusArea[uuid] = button;
      button.connect('destroy', () => {
        if (Main.panel.statusArea[uuid] === button)
          delete Main.panel.statusArea[uuid];
      });
    },
  },
};

export function resetState() {
  state.timers.length = 0;
  state.removed.length = 0;
  state.panelAdds.length = 0;
  state.panelAddFailuresRemaining = 0;
  state.dbusCalls.length = 0;
  state.deferred.length = 0;
  state.defer = {};
  state.responses = {};
  state.prefOpened = 0;
  Main.panel.statusArea = {};
}
"""
        harness = r"""
import {resetState, state, GLib, Main} from './stubs.mjs';
import {Tm2119PowerIndicator} from './indicator.mjs';

class FakeSettings {
  constructor(values = {}) {
    this.values = {'panel-box': 'right', 'panel-position': 0, ...values};
    this.handlers = new Map();
    this.nextId = 1;
  }
  get_string(key) {
    const value = this.values[key];
    if (value instanceof Error)
      throw value;
    return value;
  }
  get_int(key) {
    const value = this.values[key];
    if (value instanceof Error)
      throw value;
    return value;
  }
  connect(signal, callback) {
    const id = this.nextId++;
    this.handlers.set(id, {signal, callback});
    return id;
  }
  disconnect(id) { this.handlers.delete(id); }
  set(key, value) {
    this.values[key] = value;
    this.emit(`changed::${key}`);
  }
  emit(signal) {
    for (const handler of [...this.handlers.values()]) {
      if (handler.signal === signal)
        handler.callback();
    }
  }
}

function assert(condition, message) {
  if (!condition)
    throw new Error(message);
}
function assertEqual(actual, expected, message) {
  if (actual !== expected) {
    throw new Error(
      `${message}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
}
async function flush() {
  for (let index = 0; index < 40; index++)
    await Promise.resolve();
}
function status(overrides = {}) {
  return {
    power_source: 'battery',
    battery_percentage: 42,
    automatic_policy: true,
    base_profile: 'balanced',
    effective_profile: 'performance',
    active_policy_source: 'manual',
    low_battery: {enabled: true, active: false, threshold: 20},
    holds: {own: false, external: []},
    optimizulina: {
      active: true,
      fullscreen: true,
      scaling: {
        enabled: false,
        active: false,
        state: 'inactive',
        error: null,
      },
    },
    side_effects: {
      scaling: {enabled: false, active: false, state: 'inactive', error: null},
    },
    ...overrides,
  };
}
function policy(overrides = {}) {
  return {
    automatic_policy: true,
    game_disable_fractional_scaling: false,
    ...overrides,
  };
}
function setResponses(statusObject, policyObject) {
  state.responses.GetStatus = [JSON.stringify(statusObject)];
  state.responses.GetPolicy = [JSON.stringify(policyObject)];
}
function fakeExtension() {
  return {
    uuid: 'xiaomi-power-osd@mhe10',
    openPreferences() { state.prefOpened += 1; },
  };
}
function activeTimer(predicate) {
  return state.timers.filter(timer => !timer.removed && !timer.fired)
    .find(predicate) ?? null;
}
function findButtonByLabel(menu, labelText) {
  const stack = [...(menu.items || [])];
  while (stack.length > 0) {
    const node = stack.pop();
    if (!node)
      continue;
    if (Array.isArray(node.children))
      stack.push(...node.children);
    if (node._handlers?.clicked) {
      const labels = [];
      const collect = child => {
        if (!child)
          return;
        if (typeof child.text === 'string')
          labels.push(child.text);
        if (Array.isArray(child.children))
          child.children.forEach(collect);
      };
      collect(node);
      if (labels.includes(labelText))
        return node;
    }
  }
  return null;
}

// 1. Placement fallback, popup rendering, polling, and cleanup.
resetState();
setResponses(status(), policy());
const settings = new FakeSettings({'panel-box': 'bogus', 'panel-position': 999});
const indicator = new Tm2119PowerIndicator(fakeExtension(), settings);
indicator.start();
await flush();
assertEqual(state.panelAdds.length, 1, 'panel add count');
assertEqual(state.panelAdds[0].box, 'right', 'unknown box fallback');
assertEqual(state.panelAdds[0].position, 50, 'out-of-range position clamp');
assertEqual(state.panelAdds[0].button, indicator._button, 'panel button');
assert(indicator._button.menu.items.length >= 5, 'popup menu built');
assertEqual(indicator._panelIcon.gicon.name,
  'power-profile-performance-symbolic', 'effective profile icon');
assert(indicator._button.accessible_name.includes('Performance') &&
  indicator._button.accessible_name.includes('performance'),
  'accessible name exposes effective profile');
assertEqual(indicator._statusTitle.text, 'Performance', 'header profile');
assert(indicator._statusSource.text.includes('Battery') &&
  indicator._statusSource.text.includes('42%'), 'header power source');
assertEqual(indicator._statusOptimizulina.text,
  'Optimizulina: active, fullscreen', 'header Optimizulina');
assertEqual(indicator._statusScaling.text,
  'Fullscreen scaling: inactive', 'header scaling');
assert(indicator._profileButtons.get('performance').style_class
  .includes('tm2119-power-pill-active'), 'active profile pill');
assert(!indicator._profileButtons.get('balanced').style_class
  .includes('tm2119-power-pill-active'), 'inactive profile pill');
assertEqual(indicator._switches.get('automatic_policy').state, true,
  'automatic policy switch value');
assertEqual(indicator._switches.get('game_disable_fractional_scaling').state,
  false, 'scaling switch default off');
assertEqual(indicator._switches.get('automatic_policy').reactive, true,
  'automatic switch enabled');
assertEqual(indicator._switches.get('automatic_policy').sensitive, true,
  'automatic switch sensitive');
assert(indicator._detailLabels.base.text.includes('balanced'), 'detail base profile');
assert(indicator._detailLabels.effective.text.includes('performance'),
  'detail effective profile');
assertEqual(indicator._errorItem.visible, false, 'no initial error row');
assertEqual(state.dbusCalls.filter(call => call.method === 'GetStatus').length,
  1, 'initial GetStatus');
assertEqual(state.dbusCalls.filter(call => call.method === 'GetPolicy').length,
  1, 'initial GetPolicy');

const pollTimer = activeTimer(timer => timer.seconds && timer.interval === 2000);
assert(pollTimer, 'poll timer scheduled');
setResponses(status({effective_profile: 'power-saver'}), policy());
pollTimer.callback();
await flush();
assertEqual(indicator._panelIcon.gicon.name,
  'power-profile-power-saver-symbolic', 'icon updates on poll');
assert(indicator._profileButtons.get('power-saver').style_class
  .includes('tm2119-power-pill-active'), 'pill updates on poll');

setResponses(status({effective_profile: null}), policy());
pollTimer.callback();
await flush();
assertEqual(indicator._panelIcon.gicon.name,
  'power-profile-balanced-symbolic', 'unknown profile uses neutral icon');
assert(indicator._button.accessible_name.includes('unavailable'),
  'unknown profile accessible fallback');
assert(![...indicator._profileButtons.values()]
  .some(button => button.style_class.includes('tm2119-power-pill-active')),
  'no pill highlighted for unknown profile');

state.responses.GetStatus = new Error('status D-Bus unavailable');
pollTimer.callback();
await flush();
assertEqual(indicator._panelIcon.gicon.name, 'dialog-warning-symbolic',
  'failed status uses warning icon');
assert(indicator._button.accessible_name.includes('status unavailable'),
  'failed status accessible name');
assert(indicator._errorItem.visible, 'failed status shows error row');
assert(indicator._errorLabel.text.includes('status D-Bus unavailable'),
  'failed status error text');
assertEqual(indicator._switches.get('automatic_policy').reactive, false,
  'failed status disables switches');
assertEqual(indicator._switches.get('automatic_policy').sensitive, false,
  'failed status disables switch sensitivity');

setResponses(status({effective_profile: 'balanced'}), policy());
pollTimer.callback();
await flush();
assertEqual(indicator._panelIcon.gicon.name,
  'power-profile-balanced-symbolic', 'recovered icon');
assert(!indicator._errorItem.visible, 'recovered poll clears error row');
assertEqual(indicator._switches.get('automatic_policy').reactive, true,
  'recovered poll re-enables switches');
assertEqual(indicator._switches.get('automatic_policy').sensitive, true,
  'recovered poll re-enables switch sensitivity');

indicator.destroy();
assertEqual(indicator._button, null, 'destroy clears button');
assertEqual(settings.handlers.size, 0, 'destroy disconnects settings');
assert(pollTimer.removed, 'destroy removes poll timer');
assert(state.panelAdds[0].button.destroyed, 'destroy destroys old button');

// 2. Valid placement, reposition debounce, and pending timer cleanup.
resetState();
setResponses(status(), policy());
const settings2 = new FakeSettings({'panel-box': 'left', 'panel-position': 7});
const indicator2 = new Tm2119PowerIndicator(fakeExtension(), settings2);
indicator2.start();
await flush();
assertEqual(state.panelAdds[0].box, 'left', 'valid panel box');
assertEqual(state.panelAdds[0].position, 7, 'valid panel position');

settings2.set('panel-box', 'center');
const repositionOne = activeTimer(timer => !timer.seconds && timer.interval === 300);
assert(repositionOne, 'reposition timer scheduled');
assert(indicator2._button.menu.closedCount >= 1, 'reposition closes menu');
settings2.set('panel-position', 3);
assert(repositionOne.removed, 'second placement change cancels previous timer');
const repositionTwo = activeTimer(timer => !timer.seconds && timer.interval === 300);
assert(repositionTwo && repositionTwo !== repositionOne,
  'second reposition timer scheduled');
const oldButton = indicator2._button;
repositionTwo.fired = true;
repositionTwo.callback();
await flush();
assert(oldButton.destroyed, 'reposition destroys old button');
assertEqual(state.panelAdds.length, 2, 'reposition adds replacement button');
assertEqual(state.panelAdds[1].box, 'center', 'reposition uses new box');
assertEqual(state.panelAdds[1].position, 3, 'reposition uses new position');
assert(indicator2._button && indicator2._button !== oldButton &&
  !indicator2._button.destroyed, 'reposition creates live button');

settings2.set('panel-box', 'right');
const pendingReposition = activeTimer(
  timer => !timer.seconds && timer.interval === 300);
assert(pendingReposition, 'pending reposition timer before destroy');
indicator2.destroy();
assert(pendingReposition.removed, 'destroy cancels pending reposition timer');
const addCountBefore = state.panelAdds.length;
const staleResult = pendingReposition.callback();
assertEqual(staleResult, GLib.SOURCE_REMOVE,
  'stale reposition callback stops after destroy');
assertEqual(state.panelAdds.length, addCountBefore,
  'stale reposition callback creates no button');

// 3. Panel add failures retry once and never crash.
resetState();
setResponses(status(), policy());
state.panelAddFailuresRemaining = 1;
const indicator3 = new Tm2119PowerIndicator(fakeExtension(), new FakeSettings());
indicator3.start();
await flush();
assertEqual(state.panelAdds.length, 0, 'first panel add failed');
assertEqual(indicator3._button, null, 'failed panel button destroyed');
const addRetry = activeTimer(timer => !timer.seconds && timer.interval === 300);
assert(addRetry, 'panel add retry scheduled');
addRetry.fired = true;
addRetry.callback();
await flush();
assertEqual(state.panelAdds.length, 1, 'panel add retry succeeded');
assert(indicator3._button && !indicator3._button.destroyed,
  'retry button active');
indicator3.destroy();

resetState();
setResponses(status(), policy());
Main.panel.statusArea['xiaomi-power-osd@mhe10'] = {stale: true};
const indicator4 = new Tm2119PowerIndicator(fakeExtension(), new FakeSettings());
indicator4.start();
await flush();
assertEqual(state.panelAdds.length, 0, 'existing role blocks first add');
assertEqual(indicator4._button, null, 'existing role leaves no button');
const roleRetry = activeTimer(timer => !timer.seconds && timer.interval === 300);
if (roleRetry) {
  roleRetry.fired = true;
  roleRetry.callback();
  await flush();
}
assertEqual(state.panelAdds.length, 0, 'existing role retry does not throw');
assertEqual(indicator4._button, null, 'existing role still has no button');
delete Main.panel.statusArea['xiaomi-power-osd@mhe10'];
indicator4.destroy();

// 4. Profile selection/policy mutations, pending shield, errors, actions.
resetState();
setResponses(status(), policy());
const settings5 = new FakeSettings();
const extension5 = fakeExtension();
const indicator5 = new Tm2119PowerIndicator(extension5, settings5);
indicator5.start();
await flush();
const poll = activeTimer(timer => timer.seconds && timer.interval === 2000);

state.defer.SelectProfile = true;
indicator5._profileButtons.get('power-saver').emit('clicked');
await flush();
const selectCalls = state.dbusCalls.filter(
  call => call.method === 'SelectProfile');
assertEqual(selectCalls.length, 1, 'SelectProfile request sent');
assertEqual(JSON.stringify(selectCalls[0].payload),
  JSON.stringify(['power-saver']), 'SelectProfile argument');
const selectDeferred = state.deferred.shift();
assert(selectDeferred, 'SelectProfile deferred');

setResponses(status({effective_profile: 'performance'}), policy());
poll.callback();
await flush();
assert(indicator5._profileButtons.get('performance').style_class
  .includes('tm2119-power-pill-active'),
  'pending profile poll does not overwrite pill');
assert(!indicator5._profileButtons.get('power-saver').style_class
  .includes('tm2119-power-pill-active'),
  'pending profile not shown as applied');
indicator5._profileButtons.get('balanced').emit('clicked');
await flush();
assertEqual(state.dbusCalls.filter(call => call.method === 'SelectProfile').length,
  1, 'click ignored while profile selection pending');

setResponses(status({effective_profile: 'power-saver'}), policy());
selectDeferred.deliver([true]);
await flush();
assert(indicator5._profileButtons.get('power-saver').style_class
  .includes('tm2119-power-pill-active'),
  'effective pill updates after selection refresh');
assertEqual(indicator5._panelIcon.gicon.name,
  'power-profile-power-saver-symbolic', 'icon updates after selection');

state.defer.SetPolicy = true;
const autoSwitch = indicator5._switches.get('automatic_policy');
assertEqual(autoSwitch.state, true, 'automatic switch starts on');
autoSwitch.toggle();
await flush();
const policyCalls = state.dbusCalls.filter(call => call.method === 'SetPolicy');
assertEqual(policyCalls.length, 1, 'SetPolicy request sent');
assertEqual(policyCalls[0].payload[0],
  '{"automatic_policy":false}', 'partial SetPolicy payload');
assertEqual(autoSwitch.reactive, false, 'pending switch shielded');
assertEqual(autoSwitch.sensitive, false, 'pending switch not sensitive');
const policyCallCountBeforeToggle = state.dbusCalls.filter(
  call => call.method === 'SetPolicy').length;
autoSwitch.toggle();
await flush();
assertEqual(state.dbusCalls.filter(call => call.method === 'SetPolicy').length,
  policyCallCountBeforeToggle, 'disabled pending switch ignores activation');
assertEqual(indicator5._switches.get('game_disable_fractional_scaling').reactive,
  true, 'other switch remains available');
const policyDeferred = state.deferred.shift();
assert(policyDeferred, 'SetPolicy deferred');

setResponses(status({automatic_policy: true}), policy({automatic_policy: true}));
poll.callback();
await flush();
assertEqual(autoSwitch.state, false, 'pending switch not overwritten by poll');
assertEqual(autoSwitch.reactive, false, 'pending switch stays shielded on poll');
assertEqual(autoSwitch.sensitive, false, 'pending switch stays insensitive on poll');

state.responses.SetPolicy =
  new Error('org.tm2119.PowerPolicy.AuthorizationDenied: polkit denied');
policyDeferred.deliver(state.responses.SetPolicy);
await flush();
assert(indicator5._errorItem.visible, 'rejected mutation shows error row');
assert(indicator5._errorLabel.text.includes('AuthorizationDenied'),
  'rejected mutation error text');
assertEqual(autoSwitch.state, true,
  'rejected value is not displayed as applied');
assertEqual(autoSwitch.reactive, true,
  'switch re-enabled from daemon after rejection');
assertEqual(autoSwitch.sensitive, true,
  'switch sensitivity restored from daemon after rejection');

setResponses(status({automatic_policy: true}), policy({automatic_policy: true}));
poll.callback();
await flush();
assert(!indicator5._errorItem.visible,
  'next successful refresh clears action error');

state.defer = {};
setResponses(
  status({
    optimizulina: {
      active: false,
      fullscreen: false,
      scaling: {enabled: true, active: false, state: 'inactive', error: null},
    },
    side_effects: {
      scaling: {enabled: true, active: false, state: 'inactive', error: null},
    },
  }),
  policy({game_disable_fractional_scaling: true}),
);
state.responses.SetPolicy = [
  JSON.stringify(policy({game_disable_fractional_scaling: true})),
];
const scalingSwitch = indicator5._switches.get('game_disable_fractional_scaling');
scalingSwitch.toggle();
await flush();
const lastPolicyCall = state.dbusCalls.filter(
  call => call.method === 'SetPolicy').at(-1);
assertEqual(lastPolicyCall.payload[0],
  '{"game_disable_fractional_scaling":true}',
  'scaling switch sends only its policy key');
assertEqual(scalingSwitch.state, true, 'scaling switch accepted value');
assertEqual(scalingSwitch.reactive, true, 'scaling switch available after success');

state.defer = {};
setResponses(status({effective_profile: 'balanced'}), policy());
const policyCallCount = state.dbusCalls.filter(
  call => call.method === 'GetPolicy').length;
indicator5._menu.emit('open-state-changed', true);
await flush();
assert(state.dbusCalls.filter(call => call.method === 'GetPolicy').length >
  policyCallCount, 'opening menu refreshes policy');

const refreshButton = findButtonByLabel(indicator5._menu, 'Refresh');
const settingsButton = findButtonByLabel(indicator5._menu, 'All settings');
assert(refreshButton && settingsButton, 'action buttons found');
const statusCallCount = state.dbusCalls.filter(
  call => call.method === 'GetStatus').length;
refreshButton.emit('clicked');
await flush();
assert(state.dbusCalls.filter(call => call.method === 'GetStatus').length >
  statusCallCount, 'Refresh action reloads status');
settingsButton.emit('clicked');
await flush();
assertEqual(state.prefOpened, 1, 'All settings opens preferences');

indicator5.destroy();

// 5. Stored scaling policy comes from policy/status.config, not gated status.
resetState();
setResponses(
  status({
    effective_profile: 'balanced',
    config: {automatic_policy: true, game_disable_fractional_scaling: true},
    optimizulina: {
      active: false,
      fullscreen: false,
      scaling: {enabled: false, active: false, state: 'inactive', error: null},
    },
    side_effects: {
      scaling: {enabled: false, active: false, state: 'inactive', error: null},
    },
  }),
  {automatic_policy: true},
);
const indicator6 = new Tm2119PowerIndicator(fakeExtension(), new FakeSettings());
indicator6.start();
await flush();
const storedScalingSwitch =
  indicator6._switches.get('game_disable_fractional_scaling');
assertEqual(storedScalingSwitch.state, true,
  'stored config scaling read despite gated scaling inactive');
const storedPoll = activeTimer(timer => timer.seconds && timer.interval === 2000);
setResponses(
  status({
    effective_profile: 'balanced',
    config: {automatic_policy: true, game_disable_fractional_scaling: false},
    optimizulina: {
      active: true,
      fullscreen: true,
      scaling: {enabled: true, active: true, state: 'active', error: null},
    },
    side_effects: {
      scaling: {enabled: true, active: true, state: 'active', error: null},
    },
  }),
  {automatic_policy: true},
);
storedPoll.callback();
await flush();
assertEqual(storedScalingSwitch.state, false,
  'gated scaling status does not override stored config value');
indicator6.destroy();

// 6. Policy errors survive status-only polls and retry GetPolicy until fixed.
resetState();
setResponses(status(), policy());
state.responses.GetPolicy = new Error('policy D-Bus unavailable');
const indicator7 = new Tm2119PowerIndicator(fakeExtension(), new FakeSettings());
indicator7.start();
await flush();
const autoSwitch7 = indicator7._switches.get('automatic_policy');
assertEqual(indicator7._statusTitle.text, 'Performance',
  'status remains available while policy fails');
assert(indicator7._policyError &&
  indicator7._policyError.includes('policy D-Bus unavailable'),
  'policy error retained after failed initial GetPolicy');
assertEqual(autoSwitch7.sensitive, false,
  'policy error disables switches');
assertEqual(autoSwitch7.reactive, false,
  'policy error disables switch reactivity');
const policyCallCount7 = state.dbusCalls.filter(
  call => call.method === 'GetPolicy').length;
const policyPoll = activeTimer(timer => timer.seconds && timer.interval === 2000);
setResponses(status({effective_profile: 'balanced'}), policy());
state.responses.GetPolicy = new Error('policy D-Bus still unavailable');
policyPoll.callback();
await flush();
assertEqual(state.dbusCalls.filter(call => call.method === 'GetPolicy').length,
  policyCallCount7 + 1, 'status poll retries GetPolicy while policy is errored');
assert(indicator7._policyError &&
  indicator7._policyError.includes('policy D-Bus still unavailable'),
  'successful status-only poll preserves policy error');
assert(indicator7._errorItem.visible,
  'policy error remains visible after status-only poll');
assertEqual(indicator7._panelIcon.gicon.name,
  'power-profile-balanced-symbolic', 'status-only poll still updates indicator');

setResponses(status({effective_profile: 'balanced'}), policy({automatic_policy: false}));
policyPoll.callback();
await flush();
assertEqual(indicator7._policyError, null,
  'successful GetPolicy retry clears policy error');
assert(!indicator7._errorItem.visible,
  'error row clears when policy retry succeeds');
assertEqual(autoSwitch7.sensitive, true,
  'switch becomes sensitive after policy recovery');
assertEqual(autoSwitch7.state, false,
  'switch reflects recovered policy value');
indicator7.destroy();

print('OK');
"""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "stubs.mjs").write_text(stubs)
            (base / "indicator.mjs").write_text(indicator_text)
            (base / "harness.mjs").write_text(harness)
            result = subprocess.run(
                [gjs, "-m", str(base / "harness.mjs")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

    def test_extension_lifecycle_exports_ui_version_and_isolates_indicator(self):
        import shutil
        import tempfile

        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for extension lifecycle check")
        extension_text = self.extension_js.replace(
            "import Gio from 'gi://Gio';",
            "const __events = globalThis.__extensionEvents ||= [];\n"
            "const Gio = {\n"
            "  ThemedIcon: class { constructor(props = {}) { Object.assign(this, props); } },\n"
            "  DBus: {session: {}},\n"
            "  DBusExportedObject: {\n"
            "    wrapJSObject(xml, handlers) {\n"
            "      return {\n"
            "        xml,\n"
            "        handlers,\n"
            "        export(_bus, path) { __events.push(['export', path]); },\n"
            "        unexport() { __events.push(['unexport']); },\n"
            "      };\n"
            "    },\n"
            "  },\n"
            "};",
        ).replace(
            "import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';",
            "class Extension {\n"
            "  constructor() { this.uuid = 'xiaomi-power-osd@mhe10'; }\n"
            "  getSettings() {\n"
            "    if (globalThis.__testSettingsThrow)\n"
            "      throw new Error('schema missing');\n"
            "    return {id: 'settings'};\n"
            "  }\n"
            "}",
        ).replace(
            "import * as Main from 'resource:///org/gnome/shell/ui/main.js';",
            "const Main = {\n"
            "  layoutManager: {primaryIndex: 0},\n"
            "  osdWindowManager: {\n"
            "    showOne: (...args) => __events.push(['osd', ...args.map(arg => arg?.name ?? arg)]),\n"
            "  },\n"
            "};",
        ).replace(
            "import {Tm2119PowerIndicator} from './indicator.js';",
            "class Tm2119PowerIndicator {\n"
            "  constructor(extension, settings) {\n"
            "    __events.push(['indicator-construct']);\n"
            "    this.settings = settings;\n"
            "    if (globalThis.__testIndicatorThrow)\n"
            "      throw new Error('indicator boom');\n"
            "  }\n"
            "  start() {\n"
            "    __events.push(['indicator-start']);\n"
            "    if (globalThis.__testIndicatorStartThrow)\n"
            "      throw new Error('start boom');\n"
            "  }\n"
            "  destroy() { __events.push(['indicator-destroy']); }\n"
            "}",
        )
        harness = """
import Extension from './extension.mjs';

const events = globalThis.__extensionEvents;
function names() { return events.map(entry => entry[0]); }

const extension = new Extension();
extension.enable();
if (names().join(',') !== 'export,indicator-construct,indicator-start')
  throw new Error(`unexpected enable order: ${names()}`);
if (extension._exported.handlers.GetUiVersion() !== '2')
  throw new Error('GetUiVersion did not return 2');
if (extension._exported.xml.indexOf('GetUiVersion') < 0)
  throw new Error('GetUiVersion missing from interface XML');
if (!extension._exported.handlers.GetFocusedWindowState)
  throw new Error('sensor method missing');
extension._exported.handlers.ShowWarning('Title', 'Body');
        if (!events.some(entry => entry[0] === 'osd' && entry.includes('dialog-warning-symbolic')))
          throw new Error(`ShowWarning did not use the OSD: ${JSON.stringify(events)}`);

events.length = 0;
extension.enable();
if (names().join(',') !== 'indicator-destroy,unexport,export,indicator-construct,indicator-start')
  throw new Error(`enable was not idempotent: ${names()}`);

events.length = 0;
extension.disable();
if (names().join(',') !== 'indicator-destroy,unexport')
  throw new Error(`disable cleanup mismatch: ${names()}`);

// Missing compiled schema: OSD/sensor stay exported and available.
globalThis.__testSettingsThrow = true;
events.length = 0;
const noSchema = new Extension();
noSchema.enable();
if (names().join(',') !== 'export')
  throw new Error(`missing schema did not isolate indicator: ${names()}`);
if (noSchema._exported.handlers.GetUiVersion() !== '2')
  throw new Error('UI version unavailable without settings');
noSchema._exported.handlers.ShowProfile('balanced', 'Test');
        if (!events.some(entry => entry[0] === 'osd' && entry.includes('power-profile-balanced-symbolic')))
          throw new Error('ShowProfile unavailable without settings');

// Indicator constructor failure is isolated.
globalThis.__testSettingsThrow = false;
globalThis.__testIndicatorThrow = true;
events.length = 0;
const badIndicator = new Extension();
badIndicator.enable();
if (names().join(',') !== 'export,indicator-construct')
  throw new Error(`indicator constructor failure leaked: ${names()}`);
if (badIndicator._indicator !== null || badIndicator._settings !== null)
  throw new Error('failed indicator was not cleared');

// Indicator start failure cleans up and keeps the D-Bus object exported.
globalThis.__testIndicatorThrow = false;
globalThis.__testIndicatorStartThrow = true;
events.length = 0;
const badStart = new Extension();
badStart.enable();
if (names().join(',') !== 'export,indicator-construct,indicator-start,indicator-destroy')
  throw new Error(`indicator start failure cleanup mismatch: ${names()}`);
if (badStart._indicator !== null)
  throw new Error('failed start left indicator attached');

print('OK');
"""
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "extension.mjs").write_text(extension_text)
            (Path(temporary) / "harness.mjs").write_text(harness)
            result = subprocess.run(
                [gjs, "-m", str(Path(temporary) / "harness.mjs")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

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

    def test_prefs_appearance_group_edits_panel_placement_settings(self):
        import shutil
        import tempfile

        gjs = shutil.which("gjs")
        if not gjs:
            self.skipTest("gjs not available for prefs appearance check")
        self.assertIn("this._settings = this.getSettings();", self.prefs_js)
        self.assertIn("this._buildAppearance(page);", self.prefs_js)
        stub_gi = (
            "class StubRow {\n"
            "  constructor(props = {}) { Object.assign(this, props); this._handlers = {}; }\n"
            "  connect(signal, cb) { this._handlers[signal] = cb; }\n"
            "  emit(signal) { const cb = this._handlers[signal]; if (cb) cb(); }\n"
            "}\n"
            "class StubGroup {\n"
            "  constructor(props = {}) { Object.assign(this, props); this.rows = []; }\n"
            "  add(row) { this.rows.push(row); }\n"
            "}\n"
            "const Adw = {\n"
            "  PreferencesGroup: StubGroup,\n"
            "  ComboRow: StubRow,\n"
            "  SpinRow: StubRow,\n"
            "  SwitchRow: StubRow,\n"
            "  EntryRow: StubRow,\n"
            "};\n"
            "const Gtk = {\n"
            "  StringList: {new: items => items},\n"
            "  Adjustment: class { constructor(props = {}) { Object.assign(this, props); } },\n"
            "};"
        )
        prefs_text = self.prefs_js.replace(
            "import Adw from 'gi://Adw';",
            stub_gi,
        ).replace(
            "import Gtk from 'gi://Gtk';",
            "",
        ).replace(
            "import {ExtensionPreferences, gettext as _} from "
            "'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';",
            "class ExtensionPreferences {}\nconst _ = (s) => s;",
        )
        harness = """
import Prefs from './prefs.mjs';

const writes = [];
const settings = {
  values: {'panel-box': 'bogus', 'panel-position': 0},
  get_string(key) { return this.values[key]; },
  get_int(key) { return this.values[key]; },
  set_string(key, value) { this.values[key] = value; writes.push(['string', key, value]); },
  set_int(key, value) { this.values[key] = value; writes.push(['int', key, value]); },
};
const prefs = new Prefs();
prefs._settings = settings;
const groups = [];
prefs._buildAppearance({add: group => groups.push(group)});
if (groups.length !== 1 || groups[0].title !== 'Appearance')
  throw new Error('Appearance group was not added');
const [boxRow, positionRow] = groups[0].rows;
if (boxRow.title !== 'Panel box' || positionRow.title !== 'Position in box')
  throw new Error('Appearance rows are missing titles');
if (boxRow.selected !== 2)
  throw new Error(`unknown stored box did not fall back to right: ${boxRow.selected}`);
boxRow.selected = 0;
boxRow.emit('notify::selected');
if (settings.values['panel-box'] !== 'left')
  throw new Error(`panel-box not saved: ${JSON.stringify(writes)}`);
boxRow.selected = 99;
boxRow.emit('notify::selected');
if (settings.values['panel-box'] !== 'right')
  throw new Error('out-of-range box did not fall back to right');
if (positionRow.value !== 0)
  throw new Error(`initial position wrong: ${positionRow.value}`);
positionRow.value = 999;
positionRow.emit('notify::value');
if (settings.values['panel-position'] !== 50)
  throw new Error(`position not clamped high: ${settings.values['panel-position']}`);
positionRow.value = -5;
positionRow.emit('notify::value');
if (settings.values['panel-position'] !== 0)
  throw new Error(`position not clamped low: ${settings.values['panel-position']}`);
positionRow.value = 4;
positionRow.emit('notify::value');
if (settings.values['panel-position'] !== 4)
  throw new Error(`position not saved: ${settings.values['panel-position']}`);
if (writes.filter(entry => entry[1] === 'panel-box').length !== 2 ||
    writes.filter(entry => entry[1] === 'panel-position').length !== 3)
  throw new Error(`unexpected settings writes: ${JSON.stringify(writes)}`);
print('OK');
"""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "prefs.mjs").write_text(prefs_text)
            (base / "harness.mjs").write_text(harness)
            result = subprocess.run(
                [gjs, "-m", str(base / "harness.mjs")],
                capture_output=True,
                text=True,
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
        self.assertIn("ExecStartPre=-/usr/local/bin/tm2119-cu-fix fix", service)
        self.assertNotIn("ExecStartPre=/usr/local/bin/tm2119-cu-fix fix", service)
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
