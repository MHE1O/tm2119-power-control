# Spec Delta

## MODIFIED Requirements

### Requirement: Installer installs extension settings bridge

The installer SHALL install the extension preferences UI files, the extension `ShowWarning` and `GetFocusedWindowState` method support, the system D-Bus policy file and polkit action/rule scoped to the installer's desktop user, and SHALL reload/restart the system bus so `org.tm2119.PowerPolicy` can be owned before the service starts. The service SHALL continue validating every submitted value.

#### Scenario: Desktop user can edit policy settings

- **WHEN** the installed extension preferences UI opens as the desktop user
- **THEN** it can read current policy/status, save valid changes, and reject invalid changes

#### Scenario: Non-desktop/invalid changes are denied

- **WHEN** another local user or an unauthorized caller submits a change, or any caller submits invalid policy values
- **THEN** the system integration rejects the request without altering policy files

#### Scenario: Policy service name is usable on first install

- **WHEN** `install.sh` completes and starts `tm2119-power-profile`
- **THEN** the system bus policy is reloaded/active and the service owns `org.tm2119.PowerPolicy`

### Requirement: Uninstaller restores prior conflict and managed state

`uninstall.sh` SHALL restore recorded conflict states (falcond, auto-power-profile, GSD low-battery, `amdgpu_dpm`) and TM2119-managed refresh/brightness/USB/xray/fullscreen-fractional-scaling side effects and drop-ins from saved runtime state, even when the service is already stopped. It SHALL remove TM2119 policy/conflict/runtime state and D-Bus/polkit/prefs files, keep existing RADV/ACPI/service cleanup, and tolerate missing recorded items.

#### Scenario: Previously enabled conflicts are restored

- **WHEN** `uninstall.sh` runs after installing over an enabled falcond service and auto-power-profile extension
- **THEN** both are restored to enabled state and the falcond mask is removed

#### Scenario: Previously disabled items remain disabled

- **WHEN** `uninstall.sh` runs after installing where a conflict or PPD action was disabled before install
- **THEN** that item remains disabled

#### Scenario: Managed battery side effects are restored

- **WHEN** `uninstall.sh` runs while battery side effects are active
- **THEN** display refresh/brightness, USB power-control states, the xray timer, the fullscreen scaling state, and `amdgpu_dpm` are restored and TM2119 overrides are removed

#### Scenario: Restoration works when the service is already stopped

- **WHEN** `uninstall.sh` runs with the service already stopped and saved side-effect state present
- **THEN** refresh/brightness/USB/xray/fullscreen-scaling/`amdgpu_dpm` states are restored from saved runtime state without requiring a running daemon

#### Scenario: Missing recorded item is tolerated

- **WHEN** `uninstall.sh` runs and a recorded conflicting service, extension, timer, or device has already been removed
- **THEN** uninstallation continues and reports the missing item without aborting

### Requirement: Uninstall preserves recovery state after failed restoration

Uninstall SHALL delete saved runtime/conflict state, recorded legacy ACPI module paths, and the RADV stock backup only after restoration and module cleanup are verified complete. When any conflict, side-effect (including fullscreen fractional scaling), GSD, PPD action, RADV restore, or ACPI/DKMS module cleanup fails, uninstall SHALL report the failure, exit non-zero, and retain the saved state, bundled source, and recovery helper needed for a retry.

#### Scenario: Side-effect restoration fails during uninstall

- **WHEN** uninstall cannot restore a saved refresh, brightness, USB, xray, fullscreen-scaling, or PPD action state
- **THEN** uninstall reports the failure, keeps the saved state for retry, and does not delete `/var/lib/tm2119-power` recovery data

#### Scenario: RADV stock restore fails during uninstall

- **WHEN** the RADV helper cannot restore the stock driver or is unavailable while a patched driver is installed
- **THEN** uninstall reports the failure and preserves the stock backup and a working restore path

#### Scenario: ACPI module cleanup fails during uninstall

- **WHEN** DKMS removal or legacy `acpi_call.ko` cleanup fails while automatic or legacy modules are installed
- **THEN** uninstall reports the failure, exits non-zero, and retains the recorded module paths, bundled source, and helper needed for retry
