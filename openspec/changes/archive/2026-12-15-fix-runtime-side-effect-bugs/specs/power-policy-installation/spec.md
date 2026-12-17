# Spec Delta

## ADDED Requirements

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
