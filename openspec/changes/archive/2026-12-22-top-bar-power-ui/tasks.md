# Tasks

## 1. Extension schema, metadata, and styling

- [x] 1.1 Add `gnome-extension/xiaomi-power-osd@mhe10/schemas/org.gnome.shell.extensions.xiaomi-power-osd.gschema.xml` with schema id `org.gnome.shell.extensions.xiaomi-power-osd`, path `/org/gnome/shell/extensions/xiaomi-power-osd/`, namespaced `panel-box` enum (`left`/`center`/`right`, default `right`), and `panel-position` integer (0–50, default `0`).
- [x] 1.2 Update `gnome-extension/xiaomi-power-osd@mhe10/metadata.json` with `settings-schema` set to `org.gnome.shell.extensions.xiaomi-power-osd`, update the description for the top-bar indicator, and keep existing UUID, versions, and session modes.
- [x] 1.3 Add scoped `gnome-extension/xiaomi-power-osd@mhe10/stylesheet.css` for the compact popup pill/switch/action layout without desktop notification styling.

## 2. Top-bar indicator, popup, and D-Bus isolation

- [x] 2.1 Add `GetUiVersion` (initial value `"2"`) to the `org.tm2119.PowerProfile` session D-Bus interface in `extension.js`, export the D-Bus object before starting the indicator, isolate indicator/settings startup failures so OSD/sensor methods remain available, and make `enable()` idempotent with full cleanup in `disable()`.
- [x] 2.2 Add `gnome-extension/xiaomi-power-osd@mhe10/indicator.js` implementing the `PanelMenu.Button(0.0, 'TM2119 Power', false)` panel button, dynamic effective-profile icon, accessible name, unknown/unavailable fallbacks, and 2-second asynchronous status/policy polling with cancellation and in-flight guards.
- [x] 2.3 Implement the compact popup using xray-style `PopupMenu.PopupBaseMenuItem` wrappers: status `PopupSubMenuMenuItem` updated in place, three profile pills reflecting `effective_profile` and calling `SelectProfile`, `PopupSwitchMenuItem` rows for automatic policy/scaling with partial `SetPolicy`, Refresh and All settings actions, pending-mutation shielding, inline safely formatted errors, safe defaults, and no `Main.notify`.
- [x] 2.4 Implement placement settings and repositioning from GSettings (`panel-box`, `panel-position`) with unknown/out-of-range fallbacks, tracked/cancelled reposition timeout, disposed-button guard, and safe handling when the panel role already exists or `addToStatusArea` throws.
- [x] 2.5 Fix GNOME 45/46 switch updates to use `setToggleState()` and disable pending/blocked switches with `sensitive` so keyboard activation cannot toggle them; add GJS tests for both behaviors.
- [x] 2.6 Read stored `game_disable_fractional_scaling` from policy/`status.config` instead of gated scaling status, preserve `_policyError` across successful status-only polls while retrying `GetPolicy`, and add behavior tests for these cases.

## 3. Preferences window and installer integration

- [x] 3.1 Add an Appearance group to `gnome-extension/xiaomi-power-osd@mhe10/prefs.js` using `this.getSettings()` for panel box and position, preserving all existing policy rows and status refresh behavior.
- [x] 3.2 Update `scripts/common.sh` to install the package providing `glib-compile-schemas` (`glib2` on pacman/dnf, `libglib2.0-bin` on apt).
- [x] 3.3 Update `scripts/install-power-osd.sh` to stage the extension in a temporary sibling directory, compile the schema there with `glib-compile-schemas "$STAGE/schemas"`, swap only on success while preserving the previous extension on failure, probe `GetFocusedWindowState` and `GetUiVersion` for reload warnings, and fail non-fatally from `install.sh` so the service still restarts.
- [x] 3.4 Update `tests/test_ui_install.py` and any affected install tests for the new schema file/id/path, metadata schema, schema compilation/staging/failure recovery, GetUiVersion probe, popup behavior, placement fallback/reposition cleanup, and scan all extension JS files for `Main.notify`/`notify-send`.
- [x] 3.5 Update the GJS prefs/extension harnesses to copy/stub `indicator.js` and provide `getSettings()` so existing syntax and prefs behavior tests keep passing; add focused tests for new popup/prefs behavior where practical.

## 4. Documentation and verification

- [x] 4.1 Update `docs/user/configuration.md`, `docs/user/usage.md`, and `docs/user/troubleshooting.md` for the top-bar indicator, popup controls, placement settings, D-Bus authorization, scaling/HDR behavior, and login/reload warning.
- [x] 4.2 Update `docs/architecture/overview.md` (including capability-to-spec map for `power-policy-ui`), `docs/architecture/install-and-state.md`, `docs/maintenance/repo-map.md`, `docs/maintenance/changing-the-project.md`, `docs/maintenance/testing.md`, and `README.md` component summary for the new files/schema/staging flow.
- [x] 4.3 Document deploy/post-deploy/rollback steps in `docs/maintenance/rollout-and-rollback.md`, including the single approved install that deploys the HDR-preservation fix; update `docs/operations/laptop-state.md` pending HDR note after the actual deployment.
- [x] 4.4 Run relevant unit tests, gjs syntax/prefs checks, strict OpenSpec validation, and confirm existing HDR/color-mode/RGB-range tests still pass; verify no extension code performs display writes or notification calls.
- [x] 4.5 Run an isolated headless GNOME Shell 50 check per `docs/maintenance/testing.md` for extension load, schema/prefs load, `GetUiVersion`, and top-bar indicator creation without touching the live display, dconf, or extension directory.
