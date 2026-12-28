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

### Requirement: Installer stages extension schema updates safely

The installer SHALL include the package providing `glib-compile-schemas`, compile the schema in a staged extension directory before replacing the previous extension, preserve the previous extension on failure, and continue restarting the policy service if extension installation fails.

#### Scenario: Schema compilation failure preserves the previous extension

- **WHEN** staging copy or `glib-compile-schemas` fails during extension installation
- **THEN** the previous extension directory remains usable, the failure is reported, and `install.sh` still restarts the policy service

#### Scenario: Stale Shell-loaded extension code is reported

- **WHEN** the extension files are installed and enabled while the running GNOME Shell still reports an old or missing `GetUiVersion`
- **THEN** the installer warns that a logout/login is needed to load the updated extension code

### Requirement: Update and upgrade resilience

Re-running `install.sh`, reinstalling, or upgrading packages SHALL preserve TM2119 policy settings and recorded conflict/action states. Masks, configuration, drop-ins, and extension settings SHALL use persistent locations not replaced by package upgrades. On service start and after PPD/package restarts, the daemon SHALL reassert `amdgpu_dpm` and managed side effects. Mesa RADV updates SHALL refresh fixed-driver hashes at startup, and RADV failure SHALL NOT block daemon startup.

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

#### Scenario: Mesa package update refreshes RADV verification without reinstall

- **WHEN** a system update installs a newer fixed Mesa RADV package for both installed 64-bit and i686 architectures and `tm2119-power-profile` starts without rerunning `install.sh`
- **THEN** `tm2119-cu-fix fix` verifies the updated package drivers, refreshes `/var/lib/tm2119-power/fixed-radv.manifest`, and the power-policy daemon starts

#### Scenario: RADV verification failure does not stop power policy

- **WHEN** `tm2119-power-profile` starts on an affected system with an unfixed or unverifiable RADV driver and `tm2119-cu-fix fix` exits non-zero
- **THEN** the power-policy daemon still starts and the service journal records the RADV failure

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

### Requirement: Uninstall uses the installed desktop-user record

Uninstall SHALL prefer a valid desktop user from `/etc/tm2119-power/desktop-user` when `SUDO_USER` or `logname` is unavailable or identifies a different account, and SHALL use that user's UID/session for `gdctl`, conflict restoration, and extension cleanup.

#### Scenario: Uninstall runs from a root TTY

- **WHEN** root runs uninstall without a sudo login record while the installed desktop-user file exists
- **THEN** restoration and extension cleanup target the recorded desktop user and session

### Requirement: Installer preserves ACPI module and table cleanup

Install SHALL keep `acpi_call` available through the distribution's automatic kernel-module provisioning and SHALL record legacy manually placed module paths for cleanup without treating provider-owned or DKMS destination files as legacy. Uninstall SHALL remove the utility's automatic module registration, its source and build artifacts, every recorded legacy module path, and the configfs table `aml` file before attempting to remove the table directory.

#### Scenario: Reinstall on a kernel where acpi_call already loads

- **WHEN** install runs again where `modprobe acpi_call` succeeds from a previously built or existing module
- **THEN** automatic provisioning remains registered or reused, `/proc/acpi/call` remains available, and only non-provider-owned legacy fallback artifacts are migrated or removed

#### Scenario: Uninstall removes the ACPI SSDT

- **WHEN** uninstall runs with the TM2119 configfs table loaded and automatic or legacy modules present
- **THEN** module registration and artifacts are removed, legacy module paths are removed, and the table's `aml` file and directory are removed rather than silently left loaded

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

### Requirement: Installer provisions acpi_call automatically across kernel updates

Install SHALL install kernel-module rebuild support, matching headers for the running kernel, and the distribution's kernel-header meta-package for future updates. It SHALL register the bundled `acpi_call` source for automatic rebuilds unless reusing an existing managed provider, and SHALL provision/load the module for the running kernel without manual build steps except where Secure Boot requires one-time MOK enrollment.

#### Scenario: Fresh install provisions the running kernel

- **WHEN** `install.sh` runs on a supported distribution without a pre-existing `acpi_call` module
- **THEN** `acpi_call` is provisioned and available for the running kernel without a manual build step

#### Scenario: Kernel update rebuilds the module automatically

- **WHEN** a supported distribution installs a new kernel with its matching headers
- **THEN** `acpi_call` is rebuilt for that kernel automatically without rerunning `install.sh` or any manual command

#### Scenario: Future kernel headers are kept available

- **WHEN** `install.sh` completes on a supported distribution
- **THEN** the running kernel has matching headers and the distribution's kernel-header meta-package is installed so future kernel updates receive matching headers

#### Scenario: Legacy manual modules are migrated

- **WHEN** installation or upgrade finds a recorded or unrecorded legacy manually installed `/lib/modules/*/extra/acpi_call.ko` or fallback copy
- **THEN** non-provider-owned legacy artifacts are removed or migrated so the automatic build is the single provisioning path

#### Scenario: Existing managed provider is reused

- **WHEN** an existing DKMS or akmods provider already supplies `acpi_call` for the running kernel
- **THEN** install reuses it without duplicate registration, leaves its module files intact, and still installs the bundled source for service-start recovery

#### Scenario: Secure Boot requires MOK enrollment

- **WHEN** Secure Boot is enabled and the generated module signing key is not yet enrolled
- **THEN** installation completes with concrete MOK enrollment instructions, and service startup reports the signature/MOK problem until enrollment and reboot

### Requirement: Service start self-heals missing acpi_call without package-manager calls

Before starting the policy daemon, the service SHALL ensure `/proc/acpi/call` is available by loading an existing module, triggering a scoped rebuild for the running kernel, or compiling from the installed source when matching headers exist. It SHALL NOT invoke a package manager, build unrelated DKMS modules, or synchronously regenerate initramfs, and SHALL fail with an actionable journal message distinguishing missing headers from signature/MOK failures.

#### Scenario: Missing module is rebuilt at service start

- **WHEN** the service starts on a kernel whose `acpi_call` module is not built or loaded and matching headers exist
- **THEN** the service builds and loads only the `acpi_call` module for the running kernel before applying profiles without synchronously regenerating initramfs

#### Scenario: Missing headers fail visibly without package-manager calls

- **WHEN** the service starts, the module cannot be built, and matching headers for the running kernel are missing
- **THEN** startup fails with an actionable journal message and no package manager is invoked

#### Scenario: Existing module is accepted

- **WHEN** `/proc/acpi/call` is already available or `modprobe acpi_call` succeeds
- **THEN** service startup proceeds without rebuilding the module

### Requirement: Installer provisions fixed distribution RADV drivers

Install SHALL detect whether every installed Rembrandt RADV driver path has the upstream empty-SA fix; when any path is unfixed, it SHALL provision an available fixed distribution driver for 64-bit and i686 instead of compiling Mesa, swapping conflicting packages such as `mesa-vulkan-drivers-git-freeworld` when needed. It SHALL fail with guidance, leaving the current driver unchanged, when no fixed distribution build is available.

#### Scenario: Fixed driver already installed

- **WHEN** install runs on a system whose installed Rembrandt RADV driver paths are already verified upstream-fixed
- **THEN** install leaves the driver packages unchanged and does not download or build Mesa

#### Scenario: Nobara conflicts are swapped for a fixed package

- **WHEN** install runs on Nobara with an unfixed `mesa-vulkan-drivers-git-freeworld` provider and a fixed repository replacement such as `mesa-vulkan-drivers-git`
- **THEN** install swaps the conflicting provider packages for the fixed 64-bit and i686 builds without implicit full-system upgrades

#### Scenario: Other distributions install fixed provider packages

- **WHEN** install runs on Arch, Debian, or Ubuntu with an unfixed RADV driver and a fixed repository driver package
- **THEN** install provisions the fixed repository package for the installed driver architectures

#### Scenario: No fixed distribution build is available

- **WHEN** install cannot find any fixed distribution RADV build for every installed architecture
- **THEN** install fails with actionable guidance, leaves the current driver and legacy recovery state unchanged, and does not fall back to building Mesa from source

#### Scenario: No Mesa source build in the default install

- **WHEN** install runs
- **THEN** it does not download or compile Mesa and does not install a custom RADV payload

#### Scenario: Installed RADV helper matches the repository helper

- **WHEN** install completes
- **THEN** `/usr/local/bin/tm2119-cu-fix` is installed from the repository script so service startup and driver checks use the current verification behavior

### Requirement: Installer verifies candidates and records fixed driver hashes per path

Install SHALL sandbox-verify candidate driver packages before replacing the active driver, verify all installed 64-bit and i686 driver paths after provisioning, and record each verified fixed driver hash so maintenance checks can classify mixed-architecture states per driver path. It SHALL fail non-zero without replacing the current driver when candidate verification fails, and SHALL not retire legacy recovery state when post-provision verification is incomplete.

#### Scenario: Candidate package passes sandbox verification

- **WHEN** install evaluates a candidate fixed distribution package for an installed architecture
- **THEN** it loads or inspects the candidate driver in a temporary sandbox and confirms the fixed Rembrandt populated-SA behavior before replacing the active driver

#### Scenario: Candidate package fails verification

- **WHEN** a repository candidate driver does not report the upstream-fixed Rembrandt behavior in sandbox verification
- **THEN** install does not replace the active driver, reports the failure, and exits non-zero

#### Scenario: Verified fixed hashes are recorded for both architectures

- **WHEN** install provisions fixed 64-bit and i686 drivers and verifies both installed paths
- **THEN** each verified fixed driver path has its hash recorded so later checks can evaluate the architectures independently

#### Scenario: Post-provision verification failure preserves legacy recovery state

- **WHEN** package provisioning succeeds for one architecture but post-provision verification fails for another installed path
- **THEN** install reports the unhealthy path, exits non-zero, and does not remove legacy payload, backup, or manifest recovery state

### Requirement: Legacy custom RADV artifacts retire safely after fixed provisioning

Installation SHALL retire legacy custom-patched RADV artifacts only after every installed driver path is verified upstream-fixed. Retirement SHALL remove old custom payloads, pre-fix backups, manifest state, and legacy Vulkan override files without restoring a pre-fix backup over fixed drivers. Uninstall SHALL leave fixed distribution RADV packages in place. Failure SHALL preserve recovery state and be reported.

#### Scenario: Upgrade from legacy patched install retires artifacts

- **WHEN** install upgrades a system with old custom RADV payloads, pre-fix stock backups, and legacy overrides to verified fixed distribution drivers for every installed path
- **THEN** the fixed drivers remain installed and the legacy payload, pre-fix backup, manifest, and override files are removed

#### Scenario: Legacy Vulkan overrides are removed

- **WHEN** legacy RADV retirement succeeds on a system that had old Vulkan override files
- **THEN** `/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, and `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json` are removed so applications load the fixed distribution driver

#### Scenario: Partial fixed state defers retirement

- **WHEN** one installed RADV architecture is verified fixed and another remains legacy-patched or unfixed
- **THEN** legacy payload, pre-fix backup, manifest, and override state is retained for recovery until every installed path is fixed

#### Scenario: Uninstall leaves fixed distribution RADV intact

- **WHEN** uninstall runs after a fixed distribution RADV driver was provisioned
- **THEN** the fixed driver package files remain unchanged and no pre-fix backup is restored over them

#### Scenario: Provisioning or cleanup failure preserves recovery state

- **WHEN** provisioning a fixed driver or retiring legacy RADV artifacts fails
- **THEN** the failure is reported, the failure exit is non-zero, and existing legacy recovery state is preserved for retry
