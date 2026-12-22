import Gio from 'gi://Gio';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {Tm2119PowerIndicator} from './indicator.js';

const OBJECT_PATH = '/org/tm2119/PowerProfile';
const UI_VERSION = '2';
const INTERFACE_XML = `
<node>
  <interface name="org.tm2119.PowerProfile">
    <method name="ShowProfile">
      <arg type="s" name="profile" direction="in"/>
      <arg type="s" name="source" direction="in"/>
    </method>
    <method name="ShowWarning">
      <arg type="s" name="title" direction="in"/>
      <arg type="s" name="body" direction="in"/>
    </method>
    <method name="GetFocusedWindowState">
      <arg type="b" name="fullscreen" direction="out"/>
      <arg type="u" name="pid" direction="out"/>
      <arg type="s" name="wm_class" direction="out"/>
    </method>
    <method name="GetUiVersion">
      <arg type="s" name="version" direction="out"/>
    </method>
  </interface>
</node>`;

const PROFILES = {
  'power-saver': ['Power Saver (Eco)', 'power-profile-power-saver-symbolic'],
  'balanced': ['Balanced', 'power-profile-balanced-symbolic'],
  'performance': ['Performance (Turbo)', 'power-profile-performance-symbolic'],
};

function describeError(error) {
  try {
    if (error && typeof error === 'object' && typeof error.message === 'string')
      return error.message;
    return String(error);
  } catch (_error) {
    return 'unknown error';
  }
}

export default class Tm2119PowerOsdExtension extends Extension {
  enable() {
    // GNOME Shell may call enable() again on an already-enabled extension;
    // clean up first so we never add a second panel button or D-Bus export.
    this.disable();

    this._exported = Gio.DBusExportedObject.wrapJSObject(INTERFACE_XML, {
      ShowProfile: (profile, _source) => this._showProfile(profile),
      ShowWarning: (title, body) => this._showWarning(title, body),
      GetFocusedWindowState: () => this._getFocusedWindowState(),
      GetUiVersion: () => this._getUiVersion(),
    });
    this._exported.export(Gio.DBus.session, OBJECT_PATH);

    let indicator = null;
    try {
      const settings = this.getSettings();
      indicator = new Tm2119PowerIndicator(this, settings);
      indicator.start();
      this._indicator = indicator;
      this._settings = settings;
    } catch (error) {
      console.warn(
        `[tm2119-power] top-bar UI unavailable: ${describeError(error)}`);
      try {
        indicator?.destroy();
      } catch (_error) {
        // Ignore cleanup failures for a partially initialized indicator.
      }
      this._indicator = null;
      this._settings = null;
    }
  }

  _getUiVersion() {
    return UI_VERSION;
  }

  _showProfile(profile) {
    const info = PROFILES[profile];
    if (!info)
      return;

    const [title, iconName] = info;
    this._showOsd(iconName, title, null);
  }

  _showWarning(title, body) {
    this._showOsd('dialog-warning-symbolic', title, body ?? null);
  }

  _getFocusedWindowState() {
    try {
      const window = global.display?.focus_window ?? null;
      if (!window)
        return [false, 0, ''];
      let fullscreen = false;
      try {
        fullscreen = typeof window.is_fullscreen === 'function'
          ? !!window.is_fullscreen()
          : !!window.fullscreen;
      } catch (_error) {
        fullscreen = false;
      }
      let pid = 0;
      try {
        pid = Number(window.get_pid?.() ?? 0);
        if (!Number.isFinite(pid) || pid < 0)
          pid = 0;
      } catch (_error) {
        pid = 0;
      }
      let wmClass = '';
      try {
        wmClass = window.get_wm_class?.() ?? '';
        if (typeof wmClass !== 'string')
          wmClass = String(wmClass);
      } catch (_error) {
        wmClass = '';
      }
      return [fullscreen, Math.trunc(pid), wmClass];
    } catch (_error) {
      return [false, 0, ''];
    }
  }

  _showOsd(iconName, title, body) {
    const icon = new Gio.ThemedIcon({name: iconName});
    const monitor = Main.layoutManager.primaryIndex;
    const osdWindowManager = Main.osdWindowManager;
    if (typeof osdWindowManager.showOne === 'function')
      osdWindowManager.showOne(monitor, icon, title, body);
    else
      osdWindowManager.show(monitor, icon, title, body);
  }

  disable() {
    const indicator = this._indicator;
    this._indicator = null;
    this._settings = null;
    if (indicator) {
      try {
        indicator.destroy();
      } catch (error) {
        console.warn(
          `[tm2119-power] indicator cleanup failed: ${describeError(error)}`);
      }
    }

    const exported = this._exported;
    this._exported = null;
    if (exported) {
      try {
        exported.unexport();
      } catch (error) {
        console.warn(
          `[tm2119-power] D-Bus cleanup failed: ${describeError(error)}`);
      }
    }
  }
}
