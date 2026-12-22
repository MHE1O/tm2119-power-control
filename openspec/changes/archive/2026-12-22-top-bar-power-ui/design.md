# Design

## Context

The existing extension `xiaomi-power-osd@mhe10` owns the session D-Bus OSD/sensor object (`org.tm2119.PowerProfile`) and the Adwaita preferences window. Policy reads and writes already go through the root daemon's system D-Bus API (`org.tm2119.PowerPolicy`) with the desktop-user polkit rule. The extension has no GSettings schema and no top-bar UI.

The daemon's `SetPolicy` accepts partial policy mappings and validates every key. `SelectProfile` returns only a boolean and records a manual profile choice; effective profile changes are observed through later `GetStatus` reads. The display-layout helper in `power/tm2119_power/display_layout.py` already preserves color mode and RGB range on every complete `gdctl set` write; the extension must not write display configuration itself.

## Goals / Non-Goals

**Goals:**

- Add an xray-style top-bar panel button and compact popup to the existing extension.
- Keep all settings interactions asynchronous and non-blocking in the GNOME Shell process.
- Add extension-local placement preferences with safe defaults and no impact on policy storage.
- Install the schema and extension files safely, with Shell reload detection and failure isolation.
- Keep existing OSD, fullscreen sensor, and policy behavior unchanged.

**Non-Goals:**

- No new GNOME Shell extension UUID.
- No new root helper, pkexec action, or alternate D-Bus service.
- No direct display, gsettings policy, service, or systemd manipulation from the extension.
- No low-battery/refresh-60Hz switches in the popup; those remain in `prefs.js`.
- No drag-and-drop, icon-size, tooltip, or text customization.

## Decisions

### Extension structure and failure isolation

Add `indicator.js` for the panel button, popup menu, and status polling. Keep `extension.js` as the lifecycle owner: `enable()` exports the existing `org.tm2119.PowerProfile` object first and then starts the indicator; `disable()` stops the indicator and unexports the D-Bus object. Make `enable()` idempotent by calling cleanup first, matching xray's reload-safe behavior.

Top-bar/settings startup SHALL be wrapped so a missing compiled schema or indicator initialization error is logged and does not prevent the existing session D-Bus OSD/sensor object from remaining available. `disable()` cleans up all timers, cancellable calls, the panel button, and the D-Bus export.

Add `GetUiVersion` to the `org.tm2119.PowerProfile` session D-Bus interface returning a version string (initially `"2"`). The installer probes it after enabling the extension and warns when the running Shell has not loaded the updated extension code.

Add `stylesheet.css` using the same compact pill/chip/action visual language as xray, scoped with `tm2119-power-*` classes to avoid collisions. Add an extension-local GSettings schema:

- file: `schemas/org.gnome.shell.extensions.xiaomi-power-osd.gschema.xml`
- schema id: `org.gnome.shell.extensions.xiaomi-power-osd`
- schema path: `/org/gnome/shell/extensions/xiaomi-power-osd/`
- enum id: `org.gnome.shell.extensions.xiaomi-power-osd.panel-box` (`left`=0, `center`=1, `right`=2)
- keys: `panel-box` (enum, default `right`), `panel-position` (integer 0–50, default `0`)

Declare `"settings-schema": "org.gnome.shell.extensions.xiaomi-power-osd"` in `metadata.json` and update the description to mention the top-bar indicator.

### Panel icon and status polling

Use `new PanelMenu.Button(0.0, 'TM2119 Power', false)` and `Main.panel.addToStatusArea(uuid, button, position, box)`. The icon maps `effective_profile` to the symbolic icons `power-profile-power-saver-symbolic`, `power-profile-balanced-symbolic`, and `power-profile-performance-symbolic`. An unknown or null profile uses `power-profile-balanced-symbolic` with an unavailable accessible name; a failed status read uses `dialog-warning-symbolic`. Update `accessible_name`; do not use a tooltip API that is not evidenced on GNOME 45–50.

Read status and policy with asynchronous `Gio.DBus.system.call` calls with a 5000 ms timeout and a `Gio.Cancellable`. Maintain a 2-second `GLib.timeout_add_seconds` poll, skip overlapping requests, refresh immediately on menu open and after any mutation, and cancel pending calls and timers on `disable()`. No synchronous D-Bus calls in the Shell main loop. Use `status.config.automatic_policy` and `status.config.game_disable_fractional_scaling` for stored switch values; never overwrite stored policy from the gated `optimizulina.scaling.enabled`/`side_effects.scaling.enabled` status fields. If `GetStatus` fails, keep the button with the unavailable icon. If `GetPolicy` fails, retain the policy error and retry `GetPolicy` on subsequent polls until a policy read succeeds; a status-only poll success must not clear that policy error or re-enable switches from guessed values.

### Popup menu

Build a `PanelMenu.Button` menu matching xray's compact structure:

- Status `PopupSubMenuMenuItem`: header shows effective profile, power source/battery percentage, Optimizulina active/fullscreen state, and scaling state; submenu shows detailed lines including base profile and errors. Update labels in place on polling; do not rebuild menu items while the menu or details submenu is open.
- Profile row: a `PopupBaseMenuItem` wrapper containing three `St.Button` pills (`Power Saver`, `Balanced`, `Performance`) calling `SelectProfile`. The active pill reflects `effective_profile` (the same truth as the top-bar icon); no pill is highlighted when the profile is unknown. The active profile can differ from `base_profile` during an AC game hold or low-battery override.
- Switches: `PopupSwitchMenuItem` rows for `Automatic power policy` (`automatic_policy`) and `Fullscreen fractional scaling` (`game_disable_fractional_scaling`). Use `item.setToggleState(value)` for state updates instead of assigning `item.state`, for GNOME 45/46 compatibility (the `state` setter is GNOME 47+). Use an updating guard so programmatic state changes do not send a write. Send only the changed key via partial `SetPolicy`.
- Bottom action row: a `PopupBaseMenuItem` with `St.Button` actions `Refresh` and `All settings`; `All settings` calls `extension.openPreferences()`.

While a `SetPolicy`/`SelectProfile` request is pending, or while policy is unavailable, shield the affected controls and suppress poll-driven UI overwrites so a stale poll cannot revert or re-enable them. Disable switches with `item.sensitive = false` (not only `reactive`), so a focused switch cannot still activate through keyboard Space on GNOME 45–50. After success, refresh policy/status and let subsequent polls settle the effective state; do not assume `SelectProfile` returns status. On any D-Bus or authorization error, show an inline error row in the popup, log `console.warn`, refresh from the daemon, and clear the action error on the next successful refresh or menu open; keep a `GetPolicy` error until a policy read succeeds. Safely derive text from `error?.message ?? String(error)`; do not use `Main.notify` because extension notifications are OSD-only.

### Placement settings

Defaults: `panel-box=right`, `panel-position=0`. In `prefs.js`, get settings from `ExtensionPreferences.getSettings()` and add an `Appearance` group with a `ComboRow` for panel box and a `SpinRow` for position. Keep existing policy behavior and tests intact; stub `getSettings()` in the existing GJS prefs harness where needed.

The indicator connects `changed::panel-box` and `changed::panel-position` and repositions by closing the menu, destroying the button, waiting for the BoxPointer close (300 ms), and recreating it, as xray does. Track the reposition timeout and remove it in `destroy()`, and check a destroyed flag in the callback. Unknown box values fall back to `right`; positions are clamped to `>= 0` and the schema range. If the panel role still exists or `addToStatusArea` throws, retry once after the close delay and log a warning rather than crashing the extension.

### Installer and schema handling

`scripts/common.sh` SHALL include the package supplying `glib-compile-schemas` for each supported package manager (`glib2` on pacman/dnf, `libglib2.0-bin` on apt). `scripts/install-power-osd.sh` stages the extension in a temporary sibling directory, copies the extension there, runs `glib-compile-schemas "$STAGE/schemas"` there, and only then swaps it into `$TARGET` (keeping a backup until swap succeeds). On copy/compile/swap failure it restores/keeps the previous working extension, prints the failure, and exits non-zero. `install.sh` runs the extension installer in a non-fatal wrapper so the policy service is still re-enabled/restarted and the existing extension/daemon remains usable; the installer prints a warning that the UI update failed.

After enabling, the probe checks `GetFocusedWindowState` and `GetUiVersion`; when either is absent or the UI version is stale, it prints the logout/login warning so the Shell does not silently run cached old modules/schema.

### Spec and source boundaries

- `power-policy-ui` owns top-bar, popup, authorization, placement, scaling-control, failure-isolation, and UI-capability requirements.
- `optimizulina` already owns HDR/color-mode/RGB-range preservation; the new spec references that contract instead of duplicating display-write behavior.
- `power-policy-installation` owns installing/compiling/staging the extension files and schema, preserving placement and the previous extension on failure, and service-restart resilience.
- `scripts/install-power-osd.sh` and `scripts/common.sh` own schema compilation prerequisites and staging.

## Risks / Trade-offs

- **Shell extension reload semantics:** GNOME Shell caches JS modules and schema metadata; even after a successful install, the running Shell can keep old modules until logout/login. The `GetUiVersion` probe warns explicitly rather than claiming success.
- **Polkit availability:** The desktop-user rule is installed by `install.sh` under `/etc/polkit-1/rules.d`; if it is missing or the daemon is not running, popup mutations fail and must show an inline error rather than claiming success.
- **Status polling load:** `GetStatus` is a local D-Bus call; a 2-second poll with an in-flight guard avoids overlap and matches the existing prefs refresh cadence. No display or package checks run in the extension.
- **Popup visual coupling:** Follow native GNOME Shell PopupMenu/St/PanelMenu 3-argument construction and scoped CSS; avoid custom fixed-size containers that break under different themes or GNOME 45–50.
- **Live HDR deployment:** The repo helper already preserves HDR, but `docs/operations/laptop-state.md` records that the installed helper predates the fix; the single requested install deploys the corrected `display_layout.py` before verification.
- **Rollback:** If the updated extension causes Shell issues, restore the previous extension directory from the staged backup or reinstall the last known-good extension files; the policy daemon and fixed display helper remain independent.
