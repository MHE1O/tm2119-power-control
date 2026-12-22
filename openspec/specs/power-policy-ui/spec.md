# power-policy-ui Specification

## Purpose

Defines the TM2119 extension's top-bar power indicator, compact popup controls, placement settings, and UI capability advertisement.

## Requirements

### Requirement: Top-bar power indicator shows effective profile

The installed extension SHALL display a top-bar panel button whose icon reflects the current effective power profile (`power-saver`, `balanced`, or `performance`). The icon SHALL update when the effective profile changes and SHALL show safe fallback states for unknown profiles or unreadable daemon status.

#### Scenario: Indicator reflects the effective profile

- **WHEN** `GetStatus` reports `effective_profile` as `power-saver`, `balanced`, or `performance`
- **THEN** the top-bar indicator uses the corresponding symbolic power-profile icon and exposes the profile name in its accessible name

#### Scenario: Indicator updates after a profile change

- **WHEN** the effective profile changes through Fn+K, Quick Settings, CLI, or the popup menu
- **THEN** the top-bar indicator updates to the new profile without requiring extension reload

#### Scenario: Unknown profile uses a safe fallback

- **WHEN** `GetStatus` reports a null or unknown `effective_profile`
- **THEN** the indicator remains present with a neutral power-profile icon and an unavailable accessible name, and no profile pill is highlighted

#### Scenario: Daemon unavailable is visible

- **WHEN** the policy daemon status cannot be read
- **THEN** the indicator remains present with a warning icon and the popup reports the error without crashing the Shell extension

### Requirement: OSD and sensor survive top-bar failure

The extension SHALL export its existing session D-Bus OSD/sensor methods before starting top-bar UI and SHALL keep those methods available if top-bar or settings initialization fails.

#### Scenario: Missing compiled schema does not break the sensor

- **WHEN** the extension starts without a loadable extension-local GSettings schema
- **THEN** `ShowProfile`, `ShowWarning`, and `GetFocusedWindowState` remain exported and the top-bar failure is logged

#### Scenario: Indicator failure is isolated

- **WHEN** top-bar indicator initialization or polling throws an error
- **THEN** the extension keeps running the daemon-facing OSD and focused-window sensor and disables only the top-bar UI

### Requirement: Popup menu exposes compact power controls

Clicking the top-bar indicator SHALL open a compact panel menu containing a status header with a detailed status submenu, profile selection pills, automatic-policy and fullscreen-scaling switches, and Refresh and All settings actions.

#### Scenario: Status header and details

- **WHEN** the popup opens
- **THEN** the header shows effective profile, power source and battery percentage, Optimizulina active/fullscreen state, and fullscreen scaling state, and its submenu shows detailed status including base profile and errors

#### Scenario: Profile pills select a manual profile

- **WHEN** the user activates the Power Saver, Balanced, or Performance pill
- **THEN** the extension calls `SelectProfile` for that profile, marks the effective profile pill after status refresh, and relies on subsequent status reads for the resulting effective state

#### Scenario: Automatic and scaling switches save policy

- **WHEN** the user toggles the automatic-policy or fullscreen-scaling switch
- **THEN** the extension sends a partial `SetPolicy` update for `automatic_policy` or `game_disable_fractional_scaling` and reflects the daemon's accepted stored value from policy or `status.config`, including when automatic policy is disabled

#### Scenario: Switch state updates work on GNOME 45-50

- **WHEN** a poll or policy refresh updates a switch value on GNOME Shell 45 or 46
- **THEN** the switch updates through the compatible toggle-state API without throwing and without sending a policy write

#### Scenario: Pending mutations are not overwritten by polls

- **WHEN** a `SetPolicy` or `SelectProfile` request is pending or policy is unavailable
- **THEN** affected controls are disabled so mouse or keyboard activation cannot change them, and poll updates do not overwrite their pending state until the request completes or fails

#### Scenario: Rejected update is reported

- **WHEN** `SetPolicy` or `SelectProfile` returns an authorization or validation error
- **THEN** the popup shows an inline error, does not display the requested value as applied, refreshes from the daemon, and clears the action error on the next successful refresh or menu open while retaining any `GetPolicy` failure until a policy read succeeds

#### Scenario: Refresh and All settings actions

- **WHEN** the user activates Refresh or All settings
- **THEN** Refresh reloads policy and status from the daemon, and All settings opens the existing extension preferences window

#### Scenario: Open status submenu is not churned

- **WHEN** the status poll runs while the popup or its details submenu is open
- **THEN** the extension updates existing labels in place instead of rebuilding the open menu items

### Requirement: Popup uses existing daemon authorization

Top-bar reads SHALL use the system D-Bus `org.tm2119.PowerPolicy` read methods, and top-bar mutations SHALL use `SetPolicy`/`SelectProfile` through the existing desktop-user polkit rule. The extension SHALL NOT add a privileged helper or require interactive sudo for policy edits.

#### Scenario: Desktop user edits from the popup without sudo

- **WHEN** the desktop user changes a switch or profile from the popup
- **THEN** the daemon authorizes the mutation through the existing `org.tm2119.power-policy.modify` rule without launching an additional sudo or pkexec prompt

### Requirement: Scaling popup control preserves display HDR behavior

The fullscreen-scaling switch SHALL only read and update `game_disable_fractional_scaling`; the extension SHALL NOT perform display-configuration writes. Display writes and HDR/color-mode/RGB-range preservation SHALL remain daemon-owned per the Optimizulina display-write requirements.

#### Scenario: Toggling scaling does not write display configuration directly

- **WHEN** the user enables or disables the fullscreen-scaling switch in the popup
- **THEN** the extension persists the policy key through the daemon and performs no direct `gdctl` or display configuration write

#### Scenario: HDR remains unchanged when scaling is applied or restored

- **WHEN** the daemon applies or restores scale `1` while the built-in monitor has HDR (`bt2100`) and RGB range settings
- **THEN** the current HDR color mode and RGB range are preserved as required by the Optimizulina specification

### Requirement: Top-bar placement is configurable

The extension SHALL provide extension-local GSettings keys `panel-box` (`left`, `center`, or `right`) and `panel-position` (0–50) in schema `org.gnome.shell.extensions.xiaomi-power-osd`, editable from the existing preferences window. Defaults SHALL be `right` and `0`.

#### Scenario: Placement settings relocate the indicator

- **WHEN** the user changes the panel box or position in the preferences window
- **THEN** the top-bar indicator moves to the selected panel box and index without restarting GNOME Shell

#### Scenario: Invalid placement values fall back safely

- **WHEN** a stored panel box is unknown or the position is outside the supported range
- **THEN** the extension uses the default right box and a valid non-negative position rather than failing to add the indicator

#### Scenario: Placement survives Shell restart

- **WHEN** the extension is disabled and re-enabled or the session restarts
- **THEN** the indicator is placed using the persisted GSettings values

#### Scenario: Reposition cleanup is safe

- **WHEN** the extension is disabled while a reposition timer is pending or the panel role is already occupied
- **THEN** the pending timer is removed, no disposed button is touched, and a failed add logs a warning instead of throwing

### Requirement: Top-bar UI version is advertised for reload detection

The extension SHALL expose a `GetUiVersion` session D-Bus method on `org.tm2119.PowerProfile` returning a version string for the top-bar UI implementation, used by installation to detect stale Shell-loaded modules.

#### Scenario: Installer detects stale Shell-loaded extension code

- **WHEN** `scripts/install-power-osd.sh` enables the extension in a running GNOME Shell
- **THEN** it probes `GetFocusedWindowState` and `GetUiVersion` and warns that logout/login is needed when the new UI version is not active
