import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences, gettext as _} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

const BUS_NAME = 'org.tm2119.PowerPolicy';
const OBJECT_PATH = '/org/tm2119/PowerPolicy';
const INTERFACE = 'org.tm2119.PowerPolicy';

// Keep in sync with power/tm2119_power/config.py.
const POLICY_KEYS = [
  'automatic_policy',
  'ac_profile',
  'battery_profile',
  'remember_user_profile',
  'performance_apps',
  'low_battery_enabled',
  'low_battery_threshold',
  'refresh_60hz_battery',
  'brightness_cap_enabled',
  'brightness_cap_percent',
  'usb_autosuspend_enabled',
  'usb_autosuspend_devices',
  'usb_autosuspend_exclusions',
  'xray_timer_enabled',
  'xray_timer_battery_interval',
  'idle_inhibition_enabled',
  'amdgpu_dpm_enabled',
  'game_disable_fractional_scaling',
  'activity_grace_seconds',
  'ec_poll_interval_seconds',
];

// Labels are translated where the UI is built: GNOME Shell 50's extension
// prefs service does not bind gettext until fillPreferencesWindow().
const PROFILES = [
  ['power-saver', 'Power Saver (Eco)'],
  ['balanced', 'Balanced'],
  ['performance', 'Performance (Turbo)'],
];

function callPolicy(method, params, replyType) {
  const reply = Gio.DBus.system.call_sync(
    BUS_NAME,
    OBJECT_PATH,
    INTERFACE,
    method,
    params,
    new GLib.VariantType(replyType),
    Gio.DBusCallFlags.NONE,
    5000,
    null
  );
  return reply.deepUnpack();
}

function getPolicy() {
  const [json] = callPolicy('GetPolicy', null, '(s)');
  return JSON.parse(json);
}

function getStatus() {
  return getPolicyStatus();
}

function getPolicyStatus() {
  const [json] = callPolicy('GetStatus', null, '(s)');
  return JSON.parse(json);
}

function setPolicy(policy) {
  const [json] = callPolicy(
    'SetPolicy',
    new GLib.Variant('(s)', [JSON.stringify(policy)]),
    '(s)'
  );
  return JSON.parse(json);
}

function selectProfile(profile) {
  callPolicy(
    'SelectProfile',
    new GLib.Variant('(s)', [profile]),
    '(b)'
  );
}

function commaList(value) {
  if (!Array.isArray(value))
    return '';
  return value.join(', ');
}

function parseCommaList(text) {
  return String(text || '')
    .split(',')
    .map(item => item.trim())
    .filter(item => item.length > 0);
}

function statusText(status) {
  const side = status.side_effects || {};
  const refresh = side.refresh || {};
  const brightness = side.brightness || {};
  const usb = side.usb || {};
  const xray = side.xray || {};
  const dpm = side.amdgpu_dpm || {};
  const activity = status.activity || {};
  const optimizulina = status.optimizulina || {};
  const low = status.low_battery || {};
  const holds = status.holds || {};
  const scaling = side.scaling || {};
  const usbDevices = Object.keys(usb.active_devices || {}).join(', ') || 'inactive';
  const optimizulinaText = optimizulina.active
    ? (optimizulina.fullscreen ? _('Active, fullscreen') : _('Active, windowed'))
    : _('Inactive');
  const optimizulinaDetail = [
    ...(optimizulina.game_scopes || []),
    ...((optimizulina.game_app_ids || []).map(id => `App ${id}`)),
  ].join(', ');
  const scalingText = scaling.active
    ? _('Active')
    : (scaling.state || _('Inactive'));
  return [
    `${_('Power source')}: ${status.power_source || 'unknown'} (${status.battery_percentage ?? '?'}%)`,
    `${_('Base profile')}: ${status.base_profile || 'unknown'}`,
    `${_('Effective profile')}: ${status.effective_profile || 'unknown'}`,
    `${_('Active policy source')}: ${status.active_policy_source || 'unknown'}`,
    `${_('Automatic policy')}: ${status.automatic_policy ? _('Enabled') : _('Disabled')}`,
    `${_('Game activity')}: ${activity.game_active ? (activity.game_app_ids || []).join(', ') || _('Active') : _('Inactive')}`,
    `${_('Optimizulina')}: ${optimizulinaText}${optimizulinaDetail ? ` (${optimizulinaDetail})` : ''}`,
    `${_('Performance apps')}: ${activity.performance_apps_active ? (activity.performance_app_ids || []).join(', ') : _('Inactive')}`,
    `${_('Idle/screensaver inhibition')}: ${activity.inhibition_active ? _('Active') : _('Inactive')}`,
    `${_('Low battery')}: ${low.active ? _('Power Saver active') : _('Inactive')} (${low.threshold ?? 20}%)`,
    `${_('PPD holds')}: ${holds.own ? _('own active') : _('none')}, ${(holds.external || []).length} external`,
    `${_('Refresh 60 Hz')}: ${refresh.active ? refresh.target_mode || _('Active') : _('Inactive')}`,
    `${_('Fullscreen scaling')}: ${scalingText}${scaling.error ? ` (${scaling.error})` : ''}`,
    `${_('Brightness cap')}: ${brightness.active ? _('Active') : _('Inactive')} (${brightness.percent ?? 80}%)`,
    `${_('USB autosuspend')}: ${usbDevices}`,
    `${_('Xray timer')}: ${xray.active ? `${xray.interval_seconds ?? 30}s` : _('Inactive')}`,
    `${_('amdgpu_dpm')}: ${dpm.current_enabled === true ? _('Enabled') : dpm.current_enabled === false ? _('Disabled') : _('Unknown')}`,
  ].join('\n');
}

export default class Tm2119PowerPrefs extends ExtensionPreferences {
  fillPreferencesWindow(window) {
    this._window = window;
    this._loading = false;
    this._policy = null;
    this._statusRows = [];
    this._statusTimer = null;
    this._settings = this.getSettings();

    const page = new Adw.PreferencesPage({
      title: _('Power Policy'),
      icon_name: 'power-profile-balanced-symbolic',
    });
    window.add(page);

    this._buildAppearance(page);
    this._buildGeneral(page);
    this._buildActivity(page);
    this._buildSideEffects(page);
    this._buildStatus(page);

    window.connect('close-request', () => {
      if (this._statusTimer) {
        GLib.source_remove(this._statusTimer);
        this._statusTimer = null;
      }
      this._settings = null;
      return false;
    });

    this._reload();
    this._statusTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 2, () => {
      this._refreshStatus();
      return GLib.SOURCE_CONTINUE;
    });
  }

  _toast(message) {
    if (this._window && typeof this._window.add_toast === 'function')
      this._window.add_toast(new Adw.Toast({title: message}));
    else
      console.error(message);
  }

  _reload() {
    this._loading = true;
    try {
      this._policy = getPolicy();
      this._applyPolicyToRows();
      this._refreshStatus();
    } catch (error) {
      this._policy = null;
      this._toast(`${_('Could not read power policy')}: ${error.message}`);
      this._applyPolicyToRows();
    } finally {
      this._loading = false;
    }
  }

  _applyPolicyToRows() {
    for (const [key, row] of Object.entries(this._rows || {})) {
      const value = this._policy?.[key];
      if (value === undefined) {
        if (!this._policy && row._tm2119Default !== undefined) {
          if (row instanceof Adw.SwitchRow)
            row.active = row._tm2119Default;
          else if (row instanceof Adw.SpinRow)
            row.value = row._tm2119Default;
          else if (row instanceof Adw.ComboRow)
            row.selected = row._tm2119Default;
          else if (row instanceof Adw.EntryRow)
            row.text = row._tm2119Default;
        }
        continue;
      }
      if (row instanceof Adw.SwitchRow)
        row.active = Boolean(value);
      else if (row instanceof Adw.SpinRow)
        row.value = Number(value);
      else if (row instanceof Adw.ComboRow) {
        const options = row._tm2119Options || [];
        const index = options.findIndex(option => option[0] === String(value));
        if (index >= 0)
          row.selected = index;
      } else if (row instanceof Adw.EntryRow)
        row.text = commaList(value);
    }
  }

  _save(patch) {
    if (this._loading)
      return;
    if (!this._policy) {
      this._toast(_('Could not save setting: power policy is unavailable'));
      this._reload();
      return;
    }
    const next = {...this._policy, ...patch};
    try {
      this._policy = setPolicy(next);
      this._loading = true;
      try {
        this._applyPolicyToRows();
      } finally {
        this._loading = false;
      }
      this._refreshStatus();
    } catch (error) {
      this._toast(_('Invalid or rejected setting') + `: ${error.message}`);
      this._reload();
    }
  }

  _switch(group, key, title, subtitle) {
    const row = new Adw.SwitchRow({title, subtitle: subtitle ?? ''});
    row._tm2119Default = false;
    row.connect('notify::active', () => {
      if (!this._loading)
        this._save({[key]: row.active});
    });
    group.add(row);
    this._rows = this._rows || {};
    this._rows[key] = row;
    return row;
  }

  _spin(group, key, title, lower, upper, subtitle) {
    const row = new Adw.SpinRow({
      title,
      subtitle: subtitle ?? '',
      adjustment: new Gtk.Adjustment({
        lower,
        upper,
        step_increment: 1,
        page_increment: 5,
      }),
    });
    row._tm2119Default = lower;
    row.connect('notify::value', () => {
      if (!this._loading)
        this._save({[key]: Math.round(row.value)});
    });
    group.add(row);
    this._rows = this._rows || {};
    this._rows[key] = row;
    return row;
  }

  _combo(group, key, title, options, subtitle) {
    const row = new Adw.ComboRow({
      title,
      subtitle: subtitle ?? '',
      model: Gtk.StringList.new(options.map(option => option[1])),
    });
    row._tm2119Options = options;
    row._tm2119Default = 0;
    row.connect('notify::selected', () => {
      if (!this._loading && row.selected < options.length)
        this._save({[key]: options[row.selected][0]});
    });
    group.add(row);
    this._rows = this._rows || {};
    this._rows[key] = row;
    return row;
  }

  _entry(group, key, title, guidance, subtitle) {
    const description = [guidance, subtitle].filter(Boolean).join(' ');
    const row = new Adw.EntryRow({
      title,
      tooltip_text: description,
      show_apply_button: true,
    });
    row._tm2119Default = '';
    row.connect('apply', () => {
      if (!this._loading)
        this._save({[key]: parseCommaList(row.text)});
    });
    group.add(row);
    this._rows = this._rows || {};
    this._rows[key] = row;
    return row;
  }

  _buildAppearance(page) {
    const group = new Adw.PreferencesGroup({
      title: _('Appearance'),
      description: _('Top-bar indicator placement.'),
    });
    page.add(group);

    const panelBoxes = ['left', 'center', 'right'];
    const boxRow = new Adw.ComboRow({
      title: _('Panel box'),
      subtitle: _('Which part of the top bar contains the power indicator'),
      model: Gtk.StringList.new([_('Left'), _('Center'), _('Right')]),
    });
    let currentBox = panelBoxes.indexOf(this._settings.get_string('panel-box'));
    if (currentBox < 0)
      currentBox = panelBoxes.indexOf('right');
    boxRow.selected = currentBox;
    boxRow.connect('notify::selected', () => {
      if (!this._settings)
        return;
      const selectedBox = panelBoxes[boxRow.selected] ?? 'right';
      this._settings.set_string('panel-box', selectedBox);
    });
    group.add(boxRow);

    const positionRow = new Adw.SpinRow({
      title: _('Position in box'),
      subtitle: _('Index inside the selected panel box (0 = first)'),
      adjustment: new Gtk.Adjustment({
        lower: 0,
        upper: 50,
        step_increment: 1,
        page_increment: 5,
      }),
    });
    const storedPosition = this._settings.get_int('panel-position');
    positionRow.value = Number.isFinite(storedPosition)
      ? Math.max(0, Math.min(50, Math.trunc(storedPosition)))
      : 0;
    positionRow.connect('notify::value', () => {
      if (!this._settings)
        return;
      const value = Number.isFinite(positionRow.value) ? positionRow.value : 0;
      this._settings.set_int(
        'panel-position', Math.max(0, Math.min(50, Math.round(value))));
    });
    group.add(positionRow);
  }

  _buildGeneral(page) {
    const group = new Adw.PreferencesGroup({
      title: _('General'),
      description: _('One automatic power-policy owner for AC, battery, and manual selections.'),
    });
    page.add(group);

    this._switch(group, 'automatic_policy', _('Automatic power policy'),
      _('Off leaves the current profile unchanged, releases holds/inhibitions, and restores managed side effects.'));

    const profiles = PROFILES.map(([id, label]) => [id, _(label)]);
    this._combo(group, 'ac_profile', _('Default profile on AC'), profiles,
      _('Used when no manual or activity override is active.'));
    this._combo(group, 'battery_profile', _('Default profile on battery'), profiles,
      _('Used when no manual or activity override is active.'));
    this._switch(group, 'remember_user_profile', _('Remember manual selections'),
      _('Off keeps manual choices temporary for the current power state; on persists them as the default.'));

    this._spin(group, 'activity_grace_seconds', _('Activity handoff grace (seconds)'), 0, 60,
      _('Keeps AC game/performance-app overrides through short process handoffs.'));
    this._spin(group, 'ec_poll_interval_seconds', _('EC STNM fallback poll (seconds)'), 1, 60,
      _('Polling interval for EC-only profile changes; hotkeys and PPD/UPower are event-driven.'));
  }

  _buildActivity(page) {
    const group = new Adw.PreferencesGroup({
      title: _('Activity and Low Battery'),
      description: _('Optimizulina games (Steam, launchers, and Wine/Proton) use a fixed performance hold on AC and leave battery/base profiles unchanged.'),
    });
    page.add(group);

    this._entry(group, 'performance_apps', _('Performance applications'),
      _('Desktop application IDs, comma-separated'),
      _('Configured apps hold performance on AC and leave battery/base profiles unchanged.'));

    const fixedGameRow = new Adw.ActionRow({
      title: _('Optimizulina game behavior (fixed)'),
      subtitle: _('Performance hold on AC; no forced profile change on battery. Covers Steam, Lutris, Heroic, Bottles, Gamescope, and Wine/Proton games; helpers are excluded. Not configurable.'),
    });
    fixedGameRow.set_activatable(false);
    group.add(fixedGameRow);

    this._switch(group, 'low_battery_enabled', _('Low-battery Power Saver rule'),
      _('Configurable threshold on battery; clears only on AC and re-arms on later unplug.'));
    this._spin(group, 'low_battery_threshold', _('Low-battery threshold (%)'), 0, 100,
      _('At or below this percentage on battery, Power Saver is enforced.'));

    const fixedManualRow = new Adw.ActionRow({
      title: _('Low-battery manual choice rule (fixed)'),
      subtitle: _('A manual choice wins for the rest of the discharge until AC is connected.'),
    });
    fixedManualRow.set_activatable(false);
    group.add(fixedManualRow);

    const fixedWarnRow = new Adw.ActionRow({
      title: _('Low-battery game behavior (fixed)'),
      subtitle: _('Show one OSD warning during a game, then apply Power Saver after the game exits unless manually changed.'),
    });
    fixedWarnRow.set_activatable(false);
    group.add(fixedWarnRow);
  }

  _buildSideEffects(page) {
    const group = new Adw.PreferencesGroup({
      title: _('Battery Side Effects'),
      description: _('Managed only while automatic policy is active; restored on AC, disable, stop, and uninstall.'),
    });
    page.add(group);

    this._switch(group, 'refresh_60hz_battery', _('60 Hz display refresh on battery'),
      _('Disabled by default because GNOME blanks the screen for 2–3 seconds on mode switch. When enabled, switches the built-in panel to a same-resolution 60 Hz mode on battery and restores the prior mode on AC.'));

    this._switch(group, 'game_disable_fractional_scaling', _('Disable fractional scaling during fullscreen games'),
      _('Opt-in and off by default; applies on AC and battery while a focused fullscreen Optimizulina game runs on the single built-in display. Sets scale to 1 non-persistently (brief display reconfiguration), restores the exact prior scale on focus/fullscreen/sensor loss, game exit, disable, stop, or uninstall, and is skipped with external monitors. Manual scale changes are respected.'));

    this._switch(group, 'brightness_cap_enabled', _('Brightness cap on battery'),
      _('Opt-in; caps brightness only when it exceeds the configured percentage.'));
    this._spin(group, 'brightness_cap_percent', _('Brightness cap (%)'), 1, 100,
      _('Used only when the brightness cap is enabled.'));

    this._switch(group, 'usb_autosuspend_enabled', _('USB autosuspend on battery'),
      _('Matches only the allowed vendor:product IDs; never suspends hubs, AV adapter, or unlisted devices.'));
    this._entry(group, 'usb_autosuspend_devices', _('USB autosuspend whitelist'),
      _('046d:c52f, 05e3:0749'),
      _('Comma-separated vendor:product IDs.'));
    this._entry(group, 'usb_autosuspend_exclusions', _('USB autosuspend exclusions'),
      _('Comma-separated vendor:product IDs to exclude'),
      _('Excluded IDs are never suspended even if whitelisted.'));

    this._switch(group, 'xray_timer_enabled', _('Slow xray-failover timer on battery'),
      _('Writes a persistent drop-in for xray-failover.timer; the base unit is untouched.'));
    this._spin(group, 'xray_timer_battery_interval', _('Xray timer battery interval (seconds)'), 1, 3600,
      _('Default 30 s; restored to the base interval on AC.'));

    this._switch(group, 'idle_inhibition_enabled', _('Inhibit idle and screensaver during Optimizulina games'),
      _('Acquires logind idle and session idle/screensaver inhibitors while a game is active.'));

    this._switch(group, 'amdgpu_dpm_enabled', _('Enable PPD amdgpu_dpm action'),
      _('Off by default. Forces GPU clocks to their lowest state in power-saver, which can make the desktop and browser laggy; opt in only for power measurements. Requires automatic policy; prior PPD action state is restored when automatic policy or this toggle is off.'));
  }

  _buildStatus(page) {
    const group = new Adw.PreferencesGroup({
      title: _('Status'),
      description: _('Live daemon status; updates automatically.'),
    });
    page.add(group);
    const refreshRow = new Adw.ActionRow({
      title: _('Refresh status'),
      subtitle: _('Read the current policy and side-effect state from the daemon.'),
    });
    const button = new Gtk.Button({
      label: _('Refresh'),
      valign: Gtk.Align.CENTER,
    });
    button.connect('clicked', () => this._reload());
    refreshRow.add_suffix(button);
    group.add(refreshRow);

    this._statusRow = new Adw.ActionRow({
      title: _('Current status'),
      subtitle: _('Loading…'),
    });
    this._statusRow.set_activatable(false);
    group.add(this._statusRow);

    this._statusProfileRow = new Adw.ActionRow({
      title: _('Manual profile selection'),
      subtitle: _('Selecting here records a manual choice through the daemon API.'),
    });
    const profileBox = new Gtk.Box({
      spacing: 6,
      valign: Gtk.Align.CENTER,
    });
    for (const [id, label] of PROFILES) {
      const profileButton = new Gtk.Button({label: _(label)});
      profileButton.connect('clicked', () => {
        try {
          selectProfile(id);
          this._reload();
        } catch (error) {
          this._toast(`${_('Could not select profile')}: ${error.message}`);
        }
      });
      profileBox.append(profileButton);
    }
    this._statusProfileRow.add_suffix(profileBox);
    group.add(this._statusProfileRow);
  }

  _refreshStatus() {
    if (!this._statusRow)
      return;
    try {
      const status = getStatus();
      this._statusRow.subtitle = statusText(status);
    } catch (error) {
      this._statusRow.subtitle = `${_('Unavailable')}: ${error.message}`;
    }
  }
}
