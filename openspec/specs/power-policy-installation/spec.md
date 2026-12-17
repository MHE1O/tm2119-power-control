# power-policy-installation Specification

## Purpose

Defines how installation, upgrades, and removal transfer conflicting automatic power-profile behavior into the TM2119 service, install the extension settings integration, preserve user choices and prior system state, and keep tweaks effective across package updates.

## Requirements

### Requirement: Installer disables falcond without removing its features

When `falcond.service` exists and is enabled or active, `install.sh` SHALL record its prior enable and active state once, then stop, disable, and mask it without deleting package files. The installed `tm2119-power-profile` service SHALL provide effective game profile switching and both idle and screensaver inhibition. Installation SHALL succeed when falcond is absent.

#### Scenario: Enabled falcond is stopped, masked, and recorded

- **WHEN** `install.sh` runs with `falcond.service` enabled or active
- **THEN** the service is stopped, disabled, and masked and its original state is recorded once for uninstall

#### Scenario: Missing falcond is not an error

- **WHEN** `install.sh` runs on a system without `falcond.service`
- **THEN** installation continues without failing on falcond

#### Scenario: Falcond package files remain

- **WHEN** `install.sh` disables falcond
- **THEN** `/usr/bin/falcond`, its profiles, and its package-owned files are left installed

### Requirement: Installer migrates and disables auto-power-profile

When `auto-power-profile@dmy3k.github.io` is present, `install.sh` SHALL import its supported AC/battery, `remember-user-profile`, and performance-apps list into a new TM2119 policy configuration without overwriting an existing one, record whether it was enabled once, and disable it on install/reinstall while keeping it installed. The TM2119 OSD extension SHALL remain enabled with its new settings UI and `ShowWarning` method.

#### Scenario: Configured extension settings are migrated

- **WHEN** `install.sh` first runs with the extension configured for `balanced` on AC and `power-saver` on battery
- **THEN** the persisted TM2119 policy configuration contains those values and the extension is disabled

#### Scenario: Fresh install uses defaults

- **WHEN** `install.sh` runs without the auto-power-profile extension or an existing policy configuration
- **THEN** TM2119 policy defaults are written and installation succeeds

#### Scenario: OSD extension remains enabled with settings support

- **WHEN** `install.sh` finishes installing or updating extensions
- **THEN** `xiaomi-power-osd@mhe10` is enabled, exposes its settings UI and `ShowWarning` method, and keeps existing `ShowProfile` OSD behavior

#### Scenario: Non-default performance-apps profiles are reported

- **WHEN** the old extension has `performance-apps-ac` or `performance-apps-bat` set to a non-default value
- **THEN** installation reports the value as ignored and migrates only the performance-apps list with fixed AC `performance` / unchanged battery behavior

### Requirement: Removed weak-adapter setting is not migrated

Weak-adapter protection is not part of TM2119 policy. When the old extension had weak-adapter protection enabled, `install.sh` SHALL report that the removed feature was not migrated and SHALL NOT activate weak-adapter behavior.

#### Scenario: Weak-adapter setting is not silently activated

- **WHEN** the old extension had weak-adapter protection enabled
- **THEN** installation reports that this removed feature was not migrated and does not install weak-adapter behavior

### Requirement: Installer disables GNOME low-battery automation

The installer SHALL record the desktop user's `power-saver-profile-on-low-battery` setting, disable it while installed so this daemon owns the configurable low-battery rule (default 20%), and restore the recorded value on uninstall.

#### Scenario: GSD low-battery setting is disabled

- **WHEN** `install.sh` completes
- **THEN** GNOME Settings Daemon's low-battery profile automation is disabled and the prior value is recorded

#### Scenario: GSD low-battery setting is restored

- **WHEN** `uninstall.sh` runs
- **THEN** the prior `power-saver-profile-on-low-battery` value is restored for the desktop user

### Requirement: Installer enables supported PPD GPU DPM action

`install.sh` SHALL record PPD's `amdgpu_dpm` action prior state once and, after the patched PPD service is running, enable it through PPD's supported configuration when automatic policy and the action toggle (default off) are enabled; otherwise it SHALL leave the recorded prior state. It SHALL leave the TM2119 PPD patch, `platform_profile` restriction, and EC-owned boost behavior unchanged. It SHALL NOT enable `amdgpu_panel_power` when the connector lacks `panel_power_savings`.

#### Scenario: amdgpu_dpm stays disabled by default after install

- **WHEN** `install.sh` completes on the TM2119 with the default policy and a previously disabled action
- **THEN** `powerprofilesctl list-actions` reports `amdgpu_dpm` disabled and its prior state is recorded

#### Scenario: Hardware restrictions remain unchanged

- **WHEN** `install.sh` runs
- **THEN** the TM2119 PPD patch remains applied with `platform_profile` disabled and boost writes skipped

#### Scenario: Missing panel interface is not forced

- **WHEN** the DRM connector does not expose `panel_power_savings`
- **THEN** `install.sh` does not enable `amdgpu_panel_power`

### Requirement: Daemon manages PPD GPU DPM action

While automatic policy is enabled, the daemon SHALL keep `amdgpu_dpm` enabled when its policy toggle is on and reassert it after PPD/package restarts. When automatic policy or the action toggle is disabled, the daemon SHALL restore the recorded prior `amdgpu_dpm` state, and SHALL re-enable it when both are on again.

#### Scenario: Disabling automatic policy restores the recorded action state

- **WHEN** the user turns off the master automatic-policy toggle or the `amdgpu_dpm` toggle after install
- **THEN** the daemon restores the recorded prior `amdgpu_dpm` state and re-enables/reasserts it when automation is turned back on

### Requirement: Installer installs extension settings bridge

The installer SHALL install the extension preferences UI files, the extension `ShowWarning` method support, the system D-Bus policy file and polkit action/rule scoped to the installer's desktop user, and SHALL reload/restart the system bus so `org.tm2119.PowerPolicy` can be owned before the service starts. The service SHALL continue validating every submitted value.

#### Scenario: Desktop user can edit policy settings

- **WHEN** the installed extension preferences UI opens as the desktop user
- **THEN** it can read current policy/status, save valid changes, and reject invalid changes

#### Scenario: Non-desktop/invalid changes are denied

- **WHEN** another local user or an unauthorized caller submits a change, or any caller submits invalid policy values
- **THEN** the system integration rejects the request without altering policy files

#### Scenario: Policy service name is usable on first install

- **WHEN** `install.sh` completes and starts `tm2119-power-profile`
- **THEN** the system bus policy is reloaded/active and the service owns `org.tm2119.PowerPolicy`

### Requirement: Update and upgrade resilience

Re-running `install.sh`, reinstalling the project, or upgrading related packages SHALL preserve existing TM2119 policy settings and original recorded conflict/action states. Masks, configuration, drop-ins, and extension settings SHALL live in persistent locations not replaced by package upgrades. On service start and after PPD/package restarts, the daemon SHALL reassert `amdgpu_dpm` and managed side effects according to master/action-toggle state.

#### Scenario: Reinstall preserves user policy and original records

- **WHEN** `install.sh` runs again after the user changed policy settings in the extension UI
- **THEN** the user's policy settings remain and the original falcond/extension/GSD/PPD prior states are not overwritten

#### Scenario: Falcond upgrade cannot re-enable the service

- **WHEN** the falcond package is updated and its unit file is reinstalled while the mask is present
- **THEN** `falcond.service` remains disabled/masked until uninstall

#### Scenario: PPD restart reasserts configured action

- **WHEN** `power-profiles-daemon.service` restarts after installation
- **THEN** the TM2119 daemon re-enables `amdgpu_dpm` according to policy/toggle state without requiring reinstall

#### Scenario: Xray timer update keeps battery override effective

- **WHEN** the base `xray-failover.timer` is updated and the laptop is on battery
- **THEN** the persisted TM2119 timer override limits the timer to the configured battery interval on the next reconcile

### Requirement: Uninstaller restores prior conflict and managed state

`uninstall.sh` SHALL restore recorded conflict states (falcond, auto-power-profile, GSD low-battery, `amdgpu_dpm`) and TM2119-managed refresh/brightness/USB/xray side effects and drop-ins from saved runtime state, even when the service is already stopped. It SHALL remove TM2119 policy/conflict/runtime state and D-Bus/polkit/prefs files, keep existing RADV/ACPI/service cleanup, and tolerate missing recorded items.

#### Scenario: Previously enabled conflicts are restored

- **WHEN** `uninstall.sh` runs after installing over an enabled falcond service and auto-power-profile extension
- **THEN** both are restored to enabled state and the falcond mask is removed

#### Scenario: Previously disabled items remain disabled

- **WHEN** `uninstall.sh` runs after installing where a conflict or PPD action was disabled before install
- **THEN** that item remains disabled

#### Scenario: Managed battery side effects are restored

- **WHEN** `uninstall.sh` runs while battery side effects are active
- **THEN** display refresh/brightness, USB power-control states, the xray timer, and `amdgpu_dpm` are restored and TM2119 overrides are removed

#### Scenario: Restoration works when the service is already stopped

- **WHEN** `uninstall.sh` runs with the service already stopped and saved side-effect state present
- **THEN** refresh/brightness/USB/xray/`amdgpu_dpm` states are restored from saved runtime state without requiring a running daemon

#### Scenario: Missing recorded item is tolerated

- **WHEN** `uninstall.sh` runs and a recorded conflicting service, extension, timer, or device has already been removed
- **THEN** uninstallation continues and reports the missing item without aborting

### Requirement: Uninstall preserves recovery state after failed restoration

Uninstall SHALL delete saved runtime/conflict state and the RADV stock backup only after restoration is verified complete. When any conflict, side-effect, GSD, PPD action, or RADV restore fails, uninstall SHALL report the failure, exit non-zero, and retain the saved state and recovery helper needed for a retry.

#### Scenario: Side-effect restoration fails during uninstall

- **WHEN** uninstall cannot restore a saved refresh, brightness, USB, xray, or PPD action state
- **THEN** uninstall reports the failure, keeps the saved state for retry, and does not delete `/var/lib/tm2119-power` recovery data

#### Scenario: RADV stock restore fails during uninstall

- **WHEN** the RADV helper cannot restore the stock driver or is unavailable while a patched driver is installed
- **THEN** uninstall reports the failure and preserves the stock backup and a working restore path

### Requirement: Uninstall uses the installed desktop-user record

Uninstall SHALL prefer a valid desktop user from `/etc/tm2119-power/desktop-user` when `SUDO_USER` or `logname` is unavailable or identifies a different account, and SHALL use that user's UID/session for `gdctl`, conflict restoration, and extension cleanup.

#### Scenario: Uninstall runs from a root TTY

- **WHEN** root runs uninstall without a sudo login record while the installed desktop-user file exists
- **THEN** restoration and extension cleanup target the recorded desktop user and session

### Requirement: Installer preserves ACPI module and table cleanup

Install SHALL retain or recreate the fallback `acpi_call.ko` whenever a custom module is used and SHALL record every kernel module path it installs. Uninstall SHALL remove all recorded module paths and remove the configfs table `aml` file before attempting to remove the table directory.

#### Scenario: Reinstall on a kernel where acpi_call already loads

- **WHEN** install runs again where `modprobe acpi_call` succeeds from a previously built module
- **THEN** the fallback `/usr/local/lib/tm2119-power/acpi_call.ko` remains available for `ensure_acpi`

#### Scenario: Uninstall removes the ACPI SSDT

- **WHEN** uninstall runs with the TM2119 configfs table loaded
- **THEN** the table's `aml` file and directory are removed rather than silently left loaded

### Requirement: OSD extension enable failure does not abort install

The OSD installer SHALL tolerate GNOME Shell's refusal to enable an extension that the running shell has not yet scanned, SHALL continue installation, and SHALL inform the user that a logout/login may be needed.

#### Scenario: First install into a running GNOME Shell

- **WHEN** the extension files are copied but the running GNOME Shell cannot enable the newly copied extension yet
- **THEN** installation continues and reports that the extension will activate after login

### Requirement: Policy migration reports the existing configuration

When no conflicting auto-power-profile extension directory is present, migration SHALL return the existing policy configuration when one exists instead of reporting defaults.

#### Scenario: Migration runs without extension files

- **WHEN** migration runs with an existing custom policy configuration and no extension directory
- **THEN** it preserves the configuration and returns the loaded values
