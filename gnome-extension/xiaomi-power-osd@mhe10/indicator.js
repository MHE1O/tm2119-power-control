import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const BUS_NAME = 'org.tm2119.PowerPolicy';
const OBJECT_PATH = '/org/tm2119/PowerPolicy';
const INTERFACE = 'org.tm2119.PowerPolicy';
const POLL_SECONDS = 2;
const DBUS_TIMEOUT_MS = 5000;
const REPOSITION_DELAY_MS = 300;
const MENU_WIDTH = 280;

const PANEL_BOXES = ['left', 'center', 'right'];
const DEFAULT_PANEL_BOX = 'right';
const MAX_PANEL_POSITION = 50;

const PROFILE_IDS = ['power-saver', 'balanced', 'performance'];
const PROFILE_LABELS = {
    'power-saver': 'Power Saver',
    'balanced': 'Balanced',
    'performance': 'Performance',
};
const PROFILE_ICONS = {
    'power-saver': 'power-profile-power-saver-symbolic',
    'balanced': 'power-profile-balanced-symbolic',
    'performance': 'power-profile-performance-symbolic',
};
const NEUTRAL_ICON = 'power-profile-balanced-symbolic';
const UNAVAILABLE_ICON = 'dialog-warning-symbolic';

function errorText(error) {
    if (error === null || error === undefined)
        return 'Unknown error';
    try {
        if (typeof error === 'object') {
            if (typeof error.message === 'string' && error.message.length > 0)
                return error.message;
            if (typeof error.toString === 'function') {
                const text = error.toString();
                if (text && text !== '[object Object]')
                    return text;
            }
        } else if (typeof error === 'string' && error.length > 0) {
            return error;
        }
        return String(error);
    } catch (_error) {
        return 'Unknown error';
    }
}

function parseJsonObject(payload, method) {
    let value;
    try {
        value = JSON.parse(typeof payload === 'string' ? payload : String(payload));
    } catch (error) {
        throw new Error(`${method} returned invalid JSON: ${errorText(error)}`);
    }
    if (!value || typeof value !== 'object' || Array.isArray(value))
        throw new Error(`${method} returned an invalid object`);
    return value;
}

function profileOrUnknown(profile) {
    if (typeof profile === 'string' && profile.length > 0)
        return profile;
    return 'unknown';
}

function powerSourceText(status) {
    if (!status || typeof status !== 'object')
        return 'Power source unavailable';
    let source = 'Unknown';
    if (status.power_source === 'ac')
        source = 'AC';
    else if (status.power_source === 'battery')
        source = 'Battery';
    else if (status.power_source)
        source = String(status.power_source);
    const percentage = Number(status.battery_percentage);
    const battery = Number.isFinite(percentage) ? `${Math.round(percentage)}%` : '?%';
    return `${source} · ${battery}`;
}

function optimizulinaText(status) {
    const info = status?.optimizulina;
    if (!info || !info.active)
        return 'Optimizulina: inactive';
    return info.fullscreen
        ? 'Optimizulina: active, fullscreen'
        : 'Optimizulina: active, windowed';
}

function scalingInfo(status) {
    const info = status?.optimizulina?.scaling ?? status?.side_effects?.scaling;
    return info && typeof info === 'object' ? info : {};
}

function scalingStateText(status) {
    if (!status)
        return 'unavailable';
    const scaling = scalingInfo(status);
    if (scaling.active)
        return 'active';
    if (typeof scaling.state === 'string' && scaling.state.length > 0)
        return scaling.state;
    return scaling.enabled ? 'enabled' : 'inactive';
}

function scalingText(status) {
    return `Fullscreen scaling: ${scalingStateText(status)}`;
}

export class Tm2119PowerIndicator {
    constructor(extension, settings) {
        this._extension = extension;
        this._uuid = extension?.uuid ?? 'xiaomi-power-osd@mhe10';
        this._settings = settings;

        this._button = null;
        this._menu = null;
        this._panelIcon = null;
        this._panelIconName = null;

        this._statusItem = null;
        this._statusTitle = null;
        this._statusSource = null;
        this._statusOptimizulina = null;
        this._statusScaling = null;
        this._detailLabels = null;
        this._profileBox = null;
        this._profileButtons = new Map();
        this._switches = new Map();
        this._errorItem = null;
        this._errorLabel = null;

        this._status = null;
        this._policy = null;
        this._statusError = null;
        this._policyError = null;
        this._actionError = null;
        this._lastLogged = new Map();

        this._pendingProfile = null;
        this._pendingPolicy = new Map();
        this._updatingControls = false;

        this._destroyed = false;
        this._timerId = 0;
        this._repositionId = 0;
        this._addRetryId = 0;
        this._settingsIds = [];

        this._inFlight = false;
        this._cancellable = null;
        this._mutationCancellables = new Set();
    }

    start() {
        if (this._destroyed)
            return;
        this._connectSettings();
        this._createButton();
        this._restartTimer();
        this._refresh({force: true, policy: true}).catch(error => {
            console.warn(`[tm2119-power] initial refresh failed: ${errorText(error)}`);
        });
    }

    destroy() {
        if (this._destroyed)
            return;
        this._destroyed = true;

        if (this._timerId) {
            GLib.source_remove(this._timerId);
            this._timerId = 0;
        }
        if (this._repositionId) {
            GLib.source_remove(this._repositionId);
            this._repositionId = 0;
        }
        if (this._addRetryId) {
            GLib.source_remove(this._addRetryId);
            this._addRetryId = 0;
        }

        for (const id of this._settingsIds) {
            try {
                this._settings?.disconnect(id);
            } catch (_error) {
                // The settings object may already be gone.
            }
        }
        this._settingsIds = [];

        if (this._cancellable) {
            this._cancellable.cancel();
            this._cancellable = null;
        }
        for (const cancellable of this._mutationCancellables) {
            try {
                cancellable.cancel();
            } catch (_error) {
                // Ignore cancellation failures during teardown.
            }
        }
        this._mutationCancellables.clear();
        this._pendingProfile = null;
        this._pendingPolicy.clear();
        this._inFlight = false;

        this._destroyButton();
        this._profileButtons.clear();
        this._switches.clear();
        this._lastLogged.clear();
        this._status = null;
        this._policy = null;
        this._statusError = null;
        this._policyError = null;
        this._actionError = null;
    }

    /* -------------------------------------------------------------- */
    /* Panel placement                                                 */
    /* -------------------------------------------------------------- */

    _connectSettings() {
        if (!this._settings || typeof this._settings.connect !== 'function')
            return;
        for (const key of ['panel-box', 'panel-position']) {
            try {
                const id = this._settings.connect(`changed::${key}`, () => this._reposition());
                this._settingsIds.push(id);
            } catch (error) {
                console.warn(`[tm2119-power] could not watch ${key}: ${errorText(error)}`);
            }
        }
    }

    _placement() {
        let box = DEFAULT_PANEL_BOX;
        let position = 0;
        try {
            const storedBox = this._settings?.get_string?.('panel-box');
            if (PANEL_BOXES.includes(storedBox))
                box = storedBox;
        } catch (error) {
            console.warn(`[tm2119-power] could not read panel-box: ${errorText(error)}`);
        }
        try {
            const rawPosition = this._settings?.get_int?.('panel-position');
            if (typeof rawPosition === 'number' && Number.isFinite(rawPosition)) {
                position = Math.max(
                    0, Math.min(MAX_PANEL_POSITION, Math.trunc(rawPosition)));
            }
        } catch (error) {
            console.warn(`[tm2119-power] could not read panel-position: ${errorText(error)}`);
        }
        return {box, position};
    }

    _createButton({retryOnFailure = true} = {}) {
        if (this._destroyed || this._button)
            return;

        const button = new PanelMenu.Button(0.0, 'TM2119 Power', false);
        this._button = button;
        this._panelIconName = null;
        this._panelIcon = new St.Icon({
            gicon: new Gio.ThemedIcon({name: NEUTRAL_ICON}),
            icon_size: 16,
            style_class: 'tm2119-power-icon',
            y_align: Clutter.ActorAlign.CENTER,
        });
        button.add_child(this._panelIcon);
        button.accessible_name = 'TM2119 Power';

        button.menu?.connect('open-state-changed', (_menu, open) => {
            if (!open || this._destroyed || this._button !== button)
                return;
            this._actionError = null;
            this._applyState();
            this._refresh({force: true, policy: true}).catch(error => {
                console.warn(`[tm2119-power] menu refresh failed: ${errorText(error)}`);
            });
        });

        this._buildMenu(button.menu);
        const {box, position} = this._placement();
        if (!this._addButton(button, box, position)) {
            this._destroyButton();
            if (retryOnFailure && !this._destroyed)
                this._scheduleAddRetry();
            return;
        }
        this._applyState();
    }

    _addButton(button, box, position) {
        try {
            const statusArea = Main.panel?.statusArea;
            if (statusArea && statusArea[this._uuid]) {
                console.warn(
                    `[tm2119-power] panel role ${this._uuid} already exists; retrying placement`);
                return false;
            }
            Main.panel.addToStatusArea(this._uuid, button, position, box);
            return true;
        } catch (error) {
            console.warn(`[tm2119-power] could not add top-bar indicator: ${errorText(error)}`);
            return false;
        }
    }

    _scheduleAddRetry() {
        if (this._addRetryId) {
            GLib.source_remove(this._addRetryId);
            this._addRetryId = 0;
        }
        this._addRetryId = GLib.timeout_add(
            GLib.PRIORITY_DEFAULT, REPOSITION_DELAY_MS, () => {
                this._addRetryId = 0;
                if (this._destroyed)
                    return GLib.SOURCE_REMOVE;
                this._createButton({retryOnFailure: false});
                return GLib.SOURCE_REMOVE;
            });
    }

    _reposition() {
        if (this._destroyed || !this._button)
            return;
        if (this._repositionId) {
            GLib.source_remove(this._repositionId);
            this._repositionId = 0;
        }
        if (this._addRetryId) {
            GLib.source_remove(this._addRetryId);
            this._addRetryId = 0;
        }
        try {
            this._button.menu?.close();
        } catch (error) {
            console.warn(`[tm2119-power] could not close menu for reposition: ${errorText(error)}`);
        }
        this._repositionId = GLib.timeout_add(
            GLib.PRIORITY_DEFAULT, REPOSITION_DELAY_MS, () => {
                this._repositionId = 0;
                if (this._destroyed)
                    return GLib.SOURCE_REMOVE;
                this._destroyButton();
                this._createButton();
                return GLib.SOURCE_REMOVE;
            });
    }

    _destroyButton() {
        const button = this._button;
        this._button = null;
        this._menu = null;
        this._panelIcon = null;
        this._panelIconName = null;
        this._statusItem = null;
        this._statusTitle = null;
        this._statusSource = null;
        this._statusOptimizulina = null;
        this._statusScaling = null;
        this._detailLabels = null;
        this._profileBox = null;
        this._profileButtons.clear();
        this._switches.clear();
        this._errorItem = null;
        this._errorLabel = null;
        if (!button)
            return;
        try {
            button.destroy();
        } catch (error) {
            console.warn(`[tm2119-power] could not destroy panel button: ${errorText(error)}`);
        }
    }

    /* -------------------------------------------------------------- */
    /* Popup menu                                                      */
    /* -------------------------------------------------------------- */

    _buildMenu(menu) {
        if (!menu)
            return;
        this._menu = menu;
        menu.removeAll();
        menu.box?.add_style_class_name?.('tm2119-power-menu');

        const statusItem = new PopupMenu.PopupSubMenuMenuItem('', false);
        statusItem.label.visible = false;
        statusItem.add_style_class_name('tm2119-power-status-item');

        const statusBox = new St.BoxLayout({
            vertical: true,
            style_class: 'tm2119-power-status-box',
            x_expand: true,
        });
        statusBox.set_width(MENU_WIDTH);
        this._statusTitle = new St.Label({
            text: 'TM2119 Power',
            style_class: 'tm2119-power-title',
        });
        this._statusSource = new St.Label({
            text: 'Loading status…',
            style_class: 'tm2119-power-source',
        });
        this._statusOptimizulina = new St.Label({
            text: 'Optimizulina: loading…',
            style_class: 'tm2119-power-layer',
        });
        this._statusScaling = new St.Label({
            text: 'Fullscreen scaling: loading…',
            style_class: 'tm2119-power-muted',
        });
        for (const label of [
            this._statusTitle,
            this._statusSource,
            this._statusOptimizulina,
            this._statusScaling,
        ]) {
            label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            statusBox.add_child(label);
        }
        statusItem.insert_child_at_index(statusBox, 1);
        statusItem.label_actor = this._statusTitle;
        this._statusItem = statusItem;

        const detailItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
        });
        detailItem.add_style_class_name('tm2119-power-bar-item');
        const detailBox = new St.BoxLayout({
            vertical: true,
            style_class: 'tm2119-power-detail-box',
            x_expand: true,
        });
        detailBox.set_width(MENU_WIDTH - 20);
        this._detailLabels = {};
        for (const [key, text] of [
            ['base', 'Base profile: unknown'],
            ['effective', 'Effective profile: unknown'],
            ['source', 'Active policy source: unknown'],
            ['automatic', 'Automatic policy: unknown'],
            ['power', 'Power source: unavailable'],
            ['optimizulina', 'Optimizulina: unknown'],
            ['scaling', 'Fullscreen scaling: unknown'],
            ['lowBattery', 'Low battery: unknown'],
            ['holds', 'PPD holds: unknown'],
            ['error', ''],
        ]) {
            const label = new St.Label({
                text,
                style_class: key === 'error'
                    ? 'tm2119-power-error'
                    : 'tm2119-power-detail',
            });
            label.clutter_text.line_wrap = true;
            label.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
            label.set_width(MENU_WIDTH - 32);
            if (key === 'error')
                label.visible = false;
            detailBox.add_child(label);
            this._detailLabels[key] = label;
        }
        detailItem.add_child(detailBox);
        statusItem.menu.addMenuItem(detailItem);
        menu.addMenuItem(statusItem);

        const profileItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
        });
        profileItem.add_style_class_name('tm2119-power-bar-item');
        this._profileBox = new St.BoxLayout({
            x_expand: true,
            style_class: 'tm2119-power-pill-row',
        });
        for (const profile of PROFILE_IDS) {
            const button = new St.Button({
                style_class: 'tm2119-power-pill',
                x_expand: true,
                can_focus: true,
                track_hover: true,
            });
            const box = new St.BoxLayout({
                style_class: 'tm2119-power-pill-content',
                x_align: Clutter.ActorAlign.CENTER,
                y_align: Clutter.ActorAlign.CENTER,
            });
            box.add_child(new St.Icon({
                gicon: new Gio.ThemedIcon({name: PROFILE_ICONS[profile]}),
                icon_size: 14,
                y_align: Clutter.ActorAlign.CENTER,
            }));
            box.add_child(new St.Label({
                text: PROFILE_LABELS[profile],
                y_align: Clutter.ActorAlign.CENTER,
            }));
            button.set_child(box);
            button.connect('clicked', () => {
                this._selectProfile(profile).catch(error => {
                    console.warn(
                        `[tm2119-power] profile selection failed: ${errorText(error)}`);
                });
            });
            this._profileButtons.set(profile, button);
            this._profileBox.add_child(button);
        }
        profileItem.add_child(this._profileBox);
        menu.addMenuItem(profileItem);

        for (const [key, title] of [
            ['automatic_policy', 'Automatic power policy'],
            ['game_disable_fractional_scaling', 'Fullscreen fractional scaling'],
        ]) {
            const item = new PopupMenu.PopupSwitchMenuItem(title, false);
            item.add_style_class_name('tm2119-power-compact-item');
            item.label?.add_style_class_name?.('tm2119-power-switch-label');
            item.connect('toggled', (_item, state) => {
                this._onSwitchToggled(key, state);
            });
            this._switches.set(key, item);
            menu.addMenuItem(item);
        }

        this._errorItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
        });
        this._errorItem.add_style_class_name('tm2119-power-bar-item');
        this._errorItem.add_style_class_name('tm2119-power-error-row');
        this._errorLabel = new St.Label({
            text: '',
            style_class: 'tm2119-power-error-label tm2119-power-error',
        });
        this._errorLabel.clutter_text.line_wrap = true;
        this._errorLabel.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
        this._errorLabel.set_width(MENU_WIDTH - 32);
        this._errorItem.add_child(this._errorLabel);
        this._errorItem.visible = false;
        menu.addMenuItem(this._errorItem);

        const actionsItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
        });
        actionsItem.add_style_class_name('tm2119-power-bar-item');
        const actionsRow = new St.BoxLayout({
            x_expand: true,
            style_class: 'tm2119-power-actions-row',
        });
        actionsRow.add_child(this._actionButton(
            'Refresh', 'view-refresh-symbolic', () => this._onRefreshClicked()));
        actionsRow.add_child(this._actionButton(
            'All settings', 'preferences-system-symbolic', () => this._onAllSettingsClicked()));
        actionsItem.add_child(actionsRow);
        menu.addMenuItem(actionsItem);
    }

    _actionButton(labelText, iconName, onClick) {
        const button = new St.Button({
            style_class: 'tm2119-power-action-btn',
            x_expand: true,
            can_focus: true,
            track_hover: true,
        });
        const box = new St.BoxLayout({
            style_class: 'tm2119-power-action-content',
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(new St.Icon({
            gicon: new Gio.ThemedIcon({name: iconName}),
            icon_size: 13,
            y_align: Clutter.ActorAlign.CENTER,
        }));
        box.add_child(new St.Label({
            text: labelText,
            y_align: Clutter.ActorAlign.CENTER,
        }));
        button.set_child(box);
        button.connect('clicked', () => {
            try {
                onClick();
            } catch (error) {
                console.warn(`[tm2119-power] action failed: ${errorText(error)}`);
            }
        });
        return button;
    }

    /* -------------------------------------------------------------- */
    /* State rendering                                                 */
    /* -------------------------------------------------------------- */

    _displayError() {
        const errors = [this._actionError, this._statusError, this._policyError]
            .filter(Boolean);
        return errors.length > 0 ? errors.join('; ') : null;
    }

    _policyBlocked() {
        return Boolean(this._statusError || this._policyError);
    }

    _applyState() {
        if (this._destroyed)
            return;
        this._updatePanel();
        this._updateLabels();
        this._updateProfileButtons();
        this._updateSwitches();
        this._updateError();
    }

    _updatePanel() {
        if (!this._button || !this._panelIcon)
            return;
        let iconName;
        let accessibleName;
        if (this._statusError) {
            iconName = UNAVAILABLE_ICON;
            accessibleName = 'TM2119 Power: status unavailable';
        } else if (!this._status) {
            iconName = NEUTRAL_ICON;
            accessibleName = 'TM2119 Power: loading';
        } else {
            const profile = this._status.effective_profile;
            if (typeof profile === 'string' && PROFILE_ICONS[profile]) {
                iconName = PROFILE_ICONS[profile];
                accessibleName = `TM2119 Power: ${PROFILE_LABELS[profile]} (${profile})`;
            } else {
                iconName = NEUTRAL_ICON;
                accessibleName = 'TM2119 Power: profile unavailable';
            }
        }
        if (this._panelIconName !== iconName) {
            this._panelIcon.gicon = new Gio.ThemedIcon({name: iconName});
            this._panelIconName = iconName;
        }
        this._button.accessible_name = accessibleName;
    }

    _updateLabels() {
        if (!this._statusTitle && !this._detailLabels)
            return;
        const status = this._status;
        const hasStatus = Boolean(status) && !this._statusError;

        if (this._statusTitle) {
            if (this._statusError) {
                this._statusTitle.text = 'Power policy unavailable';
                this._statusTitle.style_class = 'tm2119-power-title tm2119-power-error';
            } else if (!hasStatus) {
                this._statusTitle.text = 'Loading…';
                this._statusTitle.style_class = 'tm2119-power-title';
            } else {
                const profile = status.effective_profile;
                this._statusTitle.text =
                    (typeof profile === 'string' && PROFILE_LABELS[profile])
                        ? PROFILE_LABELS[profile]
                        : 'Unknown profile';
                this._statusTitle.style_class = 'tm2119-power-title';
            }
        }

        if (this._statusSource) {
            this._statusSource.text = hasStatus
                ? powerSourceText(status)
                : (this._statusError ? 'Power source unavailable' : 'Loading status…');
            this._statusSource.style_class = this._statusError
                ? 'tm2119-power-source tm2119-power-warn'
                : 'tm2119-power-source';
        }

        if (this._statusOptimizulina) {
            this._statusOptimizulina.text = hasStatus
                ? optimizulinaText(status)
                : (this._statusError ? 'Optimizulina: unavailable' : 'Optimizulina: loading…');
        }

        if (this._statusScaling) {
            this._statusScaling.text = hasStatus
                ? scalingText(status)
                : (this._statusError ? 'Fullscreen scaling: unavailable' : 'Fullscreen scaling: loading…');
        }

        if (!this._detailLabels)
            return;
        const labels = this._detailLabels;
        if (hasStatus) {
            labels.base.text = `Base profile: ${profileOrUnknown(status.base_profile)}`;
            labels.effective.text =
                `Effective profile: ${profileOrUnknown(status.effective_profile)}`;
            labels.source.text =
                `Active policy source: ${profileOrUnknown(status.active_policy_source)}`;
            const automatic = typeof status.automatic_policy === 'boolean'
                ? status.automatic_policy
                : this._policy?.automatic_policy;
            labels.automatic.text = `Automatic policy: ${
                automatic === true ? 'Enabled' : automatic === false ? 'Disabled' : 'Unknown'}`;
            labels.power.text = `Power source: ${powerSourceText(status)}`;
            labels.optimizulina.text = optimizulinaText(status);
            const scaling = scalingInfo(status);
            const scalingError = scaling.error
                ? ` (${errorText(scaling.error)})`
                : '';
            labels.scaling.text =
                `Fullscreen scaling: ${scalingStateText(status)}${scalingError}`;
            const low = status.low_battery && typeof status.low_battery === 'object'
                ? status.low_battery
                : {};
            const lowState = low.active
                ? 'Power Saver active'
                : (low.enabled === false ? 'Disabled' : 'Inactive');
            labels.lowBattery.text =
                `Low battery: ${lowState}${low.threshold != null ? ` (${low.threshold}%)` : ''}`;
            const holds = status.holds && typeof status.holds === 'object'
                ? status.holds
                : {};
            const external = Array.isArray(holds.external) ? holds.external.length : 0;
            labels.holds.text =
                `PPD holds: ${holds.own ? 'own active' : 'none'}, ${external} external`;
        } else {
            labels.base.text = 'Base profile: unknown';
            labels.effective.text = 'Effective profile: unknown';
            labels.source.text = 'Active policy source: unknown';
            labels.automatic.text = 'Automatic policy: unknown';
            labels.power.text = 'Power source: unavailable';
            labels.optimizulina.text = 'Optimizulina: unknown';
            labels.scaling.text = 'Fullscreen scaling: unknown';
            labels.lowBattery.text = 'Low battery: unknown';
            labels.holds.text = 'PPD holds: unknown';
        }
    }

    _updateProfileButtons() {
        if (this._profileButtons.size === 0)
            return;
        const blocked = Boolean(this._pendingProfile) || this._policyBlocked();
        const effective = this._status?.effective_profile;
        for (const [profile, button] of this._profileButtons) {
            button.sensitive = !blocked;
            if (this._pendingProfile)
                continue;
            const active = typeof effective === 'string' && effective === profile;
            button.style_class = active
                ? 'tm2119-power-pill tm2119-power-pill-active'
                : 'tm2119-power-pill';
        }
    }

    _readAutomaticPolicy() {
        if (this._policy && typeof this._policy.automatic_policy === 'boolean')
            return this._policy.automatic_policy;
        const stored = this._status?.config?.automatic_policy;
        if (typeof stored === 'boolean')
            return stored;
        if (this._status && typeof this._status.automatic_policy === 'boolean')
            return this._status.automatic_policy;
        return undefined;
    }

    _readScalingPolicy() {
        if (this._policy &&
            typeof this._policy.game_disable_fractional_scaling === 'boolean') {
            return this._policy.game_disable_fractional_scaling;
        }
        const stored = this._status?.config?.game_disable_fractional_scaling;
        if (typeof stored === 'boolean')
            return stored;
        return undefined;
    }

    _updateSwitches() {
        if (this._switches.size === 0)
            return;
        const values = new Map([
            ['automatic_policy', this._readAutomaticPolicy()],
            ['game_disable_fractional_scaling', this._readScalingPolicy()],
        ]);
        const blocked = this._policyBlocked();
        this._updatingControls = true;
        try {
            for (const [key, item] of this._switches) {
                const pending = this._pendingPolicy.has(key);
                const value = values.get(key);
                const available = typeof value === 'boolean' && !blocked;
                const enabled = available && !pending;
                if (!pending && available && item.state !== value)
                    item.setToggleState(value);
                item.sensitive = enabled;
                item.reactive = enabled;
            }
        } finally {
            this._updatingControls = false;
        }
    }

    _updateError() {
        const error = this._displayError();
        if (this._errorLabel)
            this._errorLabel.text = error ? `Error: ${error}` : '';
        if (this._errorItem)
            this._errorItem.visible = Boolean(error);
        if (this._detailLabels?.error) {
            this._detailLabels.error.text = error ? `Error: ${error}` : '';
            this._detailLabels.error.visible = Boolean(error);
        }
    }

    /* -------------------------------------------------------------- */
    /* D-Bus polling and mutations                                     */
    /* -------------------------------------------------------------- */

    _restartTimer() {
        if (this._timerId) {
            GLib.source_remove(this._timerId);
            this._timerId = 0;
        }
        if (this._destroyed)
            return;
        this._timerId = GLib.timeout_add_seconds(
            GLib.PRIORITY_DEFAULT, POLL_SECONDS, () => {
                if (this._destroyed)
                    return GLib.SOURCE_REMOVE;
                this._refresh().catch(error => {
                    console.warn(`[tm2119-power] poll failed: ${errorText(error)}`);
                });
                return GLib.SOURCE_CONTINUE;
            });
    }

    _callAsync(method, parameters, replyType, cancellable) {
        return new Promise((resolve, reject) => {
            try {
                Gio.DBus.system.call(
                    BUS_NAME,
                    OBJECT_PATH,
                    INTERFACE,
                    method,
                    parameters,
                    new GLib.VariantType(replyType),
                    Gio.DBusCallFlags.NONE,
                    DBUS_TIMEOUT_MS,
                    cancellable,
                    (connection, result) => {
                        try {
                            const reply = connection.call_finish(result);
                            resolve(reply.deepUnpack());
                        } catch (error) {
                            reject(error);
                        }
                    }
                );
            } catch (error) {
                reject(error);
            }
        });
    }

    _logRequestError(source, error) {
        const text = errorText(error);
        if (this._lastLogged.get(source) === text)
            return;
        this._lastLogged.set(source, text);
        console.warn(`[tm2119-power] ${source} request failed: ${text}`);
    }

    _syncPolicyFromStatus(status) {
        if (!status || typeof status !== 'object')
            return;
        if (!this._policy || typeof this._policy !== 'object')
            this._policy = {};
        const automatic = status.config?.automatic_policy;
        if (typeof automatic === 'boolean')
            this._policy.automatic_policy = automatic;
        else if (typeof status.automatic_policy === 'boolean')
            this._policy.automatic_policy = status.automatic_policy;
        const scaling = status.config?.game_disable_fractional_scaling;
        if (typeof scaling === 'boolean')
            this._policy.game_disable_fractional_scaling = scaling;
    }

    async _refresh({force = false, policy = false, preserveActionError = false} = {}) {
        if (this._destroyed)
            return;
        if (this._inFlight && !force)
            return;
        if (this._inFlight && this._cancellable)
            this._cancellable.cancel();

        const wantPolicy = Boolean(policy || this._policyError);
        const cancellable = new Gio.Cancellable();
        this._cancellable = cancellable;
        this._inFlight = true;
        try {
            const statusPromise = this._callAsync('GetStatus', null, '(s)', cancellable)
                .then(reply => parseJsonObject(reply?.[0], 'GetStatus'));
            const policyPromise = wantPolicy
                ? this._callAsync('GetPolicy', null, '(s)', cancellable)
                    .then(reply => parseJsonObject(reply?.[0], 'GetPolicy'))
                : Promise.resolve(null);
            const results = await Promise.allSettled([statusPromise, policyPromise]);
            if (this._destroyed || cancellable.is_cancelled() ||
                this._cancellable !== cancellable) {
                return;
            }

            const statusResult = results[0];
            const policyResult = results[1];
            const statusOk = statusResult.status === 'fulfilled';
            const policyOk = policyResult.status === 'fulfilled';

            if (statusOk) {
                this._status = statusResult.value;
                this._statusError = null;
                this._lastLogged.delete('status');
                this._syncPolicyFromStatus(statusResult.value);
            } else {
                this._statusError =
                    `Status unavailable: ${errorText(statusResult.reason)}`;
                this._logRequestError('status', statusResult.reason);
            }

            if (wantPolicy) {
                if (policyOk) {
                    this._policy = policyResult.value;
                    this._policyError = null;
                    this._lastLogged.delete('policy');
                } else {
                    this._policyError =
                        `Policy unavailable: ${errorText(policyResult.reason)}`;
                    this._logRequestError('policy', policyResult.reason);
                }
            }

            if (statusOk && (!wantPolicy || policyOk) && !preserveActionError)
                this._actionError = null;

            this._applyState();
        } finally {
            if (this._cancellable === cancellable) {
                this._cancellable = null;
                this._inFlight = false;
            }
        }
    }

    _newMutationCancellable() {
        const cancellable = new Gio.Cancellable();
        this._mutationCancellables.add(cancellable);
        return cancellable;
    }

    _releaseMutationCancellable(cancellable) {
        this._mutationCancellables.delete(cancellable);
    }

    _setActionError(error) {
        this._actionError = errorText(error);
        console.warn(`[tm2119-power] action failed: ${this._actionError}`);
    }

    _onSwitchToggled(key, state) {
        if (this._destroyed || this._updatingControls)
            return;
        if (this._pendingPolicy.has(key) || this._policyBlocked()) {
            this._applyState();
            return;
        }
        this._savePolicy({[key]: Boolean(state)}).catch(error => {
            console.warn(`[tm2119-power] policy update failed: ${errorText(error)}`);
        });
    }

    async _savePolicy(patch) {
        const keys = Object.keys(patch);
        if (keys.length !== 1)
            return;
        const key = keys[0];
        if (this._destroyed || this._pendingPolicy.has(key))
            return;
        const pendingToken = {};
        this._pendingPolicy.set(key, pendingToken);
        const cancellable = this._newMutationCancellable();
        this._applyState();
        try {
            const [json] = await this._callAsync(
                'SetPolicy',
                new GLib.Variant('(s)', [JSON.stringify(patch)]),
                '(s)',
                cancellable
            );
            if (this._destroyed || cancellable.is_cancelled())
                return;
            this._policy = parseJsonObject(json, 'SetPolicy');
            this._policyError = null;
            if (this._pendingPolicy.get(key) === pendingToken)
                this._pendingPolicy.delete(key);
            this._actionError = null;
            this._applyState();
            await this._refresh({force: true, policy: true});
        } catch (error) {
            if (this._destroyed || cancellable.is_cancelled())
                return;
            if (this._pendingPolicy.get(key) === pendingToken)
                this._pendingPolicy.delete(key);
            this._setActionError(error);
            this._applyState();
            await this._refresh({
                force: true,
                policy: true,
                preserveActionError: true,
            });
        } finally {
            if (this._pendingPolicy.get(key) === pendingToken)
                this._pendingPolicy.delete(key);
            this._releaseMutationCancellable(cancellable);
        }
    }

    async _selectProfile(profile) {
        if (this._destroyed || this._pendingProfile || this._policyBlocked() ||
            !PROFILE_LABELS[profile])
            return;
        const pendingToken = {};
        this._pendingProfile = pendingToken;
        const cancellable = this._newMutationCancellable();
        this._applyState();
        try {
            const [accepted] = await this._callAsync(
                'SelectProfile',
                new GLib.Variant('(s)', [profile]),
                '(b)',
                cancellable
            );
            if (this._destroyed || cancellable.is_cancelled())
                return;
            if (accepted === false)
                throw new Error('profile selection was not accepted');
            if (this._pendingProfile === pendingToken)
                this._pendingProfile = null;
            this._actionError = null;
            this._applyState();
            await this._refresh({force: true, policy: true});
        } catch (error) {
            if (this._destroyed || cancellable.is_cancelled())
                return;
            if (this._pendingProfile === pendingToken)
                this._pendingProfile = null;
            this._setActionError(error);
            this._applyState();
            await this._refresh({
                force: true,
                policy: true,
                preserveActionError: true,
            });
        } finally {
            if (this._pendingProfile === pendingToken)
                this._pendingProfile = null;
            this._releaseMutationCancellable(cancellable);
        }
    }

    _onRefreshClicked() {
        if (this._destroyed)
            return;
        this._actionError = null;
        this._applyState();
        this._refresh({force: true, policy: true}).catch(error => {
            console.warn(`[tm2119-power] refresh failed: ${errorText(error)}`);
        });
    }

    _onAllSettingsClicked() {
        if (this._destroyed)
            return;
        try {
            if (typeof this._extension?.openPreferences !== 'function')
                throw new Error('extension preferences are unavailable');
            this._extension.openPreferences();
        } catch (error) {
            this._setActionError(error);
            this._applyState();
        }
    }
}
