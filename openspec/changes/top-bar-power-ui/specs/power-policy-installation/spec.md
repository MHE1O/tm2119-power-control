# Spec Delta

## MODIFIED Requirements

### Requirement: Installer installs extension settings bridge

The installer SHALL install the extension preferences/top-bar UI files, `ShowProfile`, `ShowWarning`, `GetFocusedWindowState`, and `GetUiVersion` method support, an extension-local GSettings schema, the D-Bus policy and desktop-user polkit action/rule, and reload/restart the system bus so `org.tm2119.PowerPolicy` can be owned before the service starts. The service SHALL validate every submitted value.

#### Scenario: Desktop user can edit policy settings

- **WHEN** the installed extension preferences UI opens as the desktop user
- **THEN** it can read current policy/status, save valid changes, and reject invalid changes

#### Scenario: Non-desktop/invalid changes are denied

- **WHEN** another local user or an unauthorized caller submits a change, or any caller submits invalid policy values
- **THEN** the system integration rejects the request without altering policy files

#### Scenario: Policy service name is usable on first install

- **WHEN** `install.sh` completes and starts `tm2119-power-profile`
- **THEN** the system bus policy is reloaded/active and the service owns `org.tm2119.PowerPolicy`

#### Scenario: Top-bar UI and placement schema are installed

- **WHEN** `install.sh` installs or updates `xiaomi-power-osd@mhe10`
- **THEN** the installed extension includes the top-bar popup files and a compiled extension-local GSettings schema, and the extension remains enabled with its settings UI

#### Scenario: Reinstall preserves top-bar placement

- **WHEN** `install.sh` re-runs after the user changes the top-bar panel box or position
- **THEN** the persisted GSettings placement values remain in the desktop user's dconf and are used by the re-enabled extension

#### Scenario: Reinstall preserves existing extension policy behavior

- **WHEN** extension files are reinstalled over an existing working extension
- **THEN** `ShowProfile`, `ShowWarning`, `GetFocusedWindowState`, and existing preferences behavior remain available

## ADDED Requirements

### Requirement: Installer stages extension schema updates safely

The installer SHALL include the package providing `glib-compile-schemas`, compile the schema in a staged extension directory before replacing the previous extension, preserve the previous extension on failure, and continue restarting the policy service if extension installation fails.

#### Scenario: Schema compilation failure preserves the previous extension

- **WHEN** staging copy or `glib-compile-schemas` fails during extension installation
- **THEN** the previous extension directory remains usable, the failure is reported, and `install.sh` still restarts the policy service

#### Scenario: Stale Shell-loaded extension code is reported

- **WHEN** the extension files are installed and enabled while the running GNOME Shell still reports an old or missing `GetUiVersion`
- **THEN** the installer warns that a logout/login is needed to load the updated extension code
