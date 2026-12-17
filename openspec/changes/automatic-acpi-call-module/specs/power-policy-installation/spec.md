# power-policy-installation Delta

## MODIFIED Requirements

### Requirement: Installer preserves ACPI module and table cleanup

Install SHALL keep `acpi_call` available through the distribution's automatic kernel-module provisioning and SHALL record legacy manually placed module paths for cleanup without treating provider-owned or DKMS destination files as legacy. Uninstall SHALL remove the utility's automatic module registration, its source and build artifacts, every recorded legacy module path, and the configfs table `aml` file before attempting to remove the table directory.

#### Scenario: Reinstall on a kernel where acpi_call already loads

- **WHEN** install runs again where `modprobe acpi_call` succeeds from a previously built or existing module
- **THEN** automatic provisioning remains registered or reused, `/proc/acpi/call` remains available, and only non-provider-owned legacy fallback artifacts are migrated or removed

#### Scenario: Uninstall removes the ACPI SSDT

- **WHEN** uninstall runs with the TM2119 configfs table loaded and automatic or legacy modules present
- **THEN** module registration and artifacts are removed, legacy module paths are removed, and the table's `aml` file and directory are removed rather than silently left loaded

### Requirement: Uninstall preserves recovery state after failed restoration

Uninstall SHALL delete saved runtime/conflict state, recorded legacy ACPI module paths, and the RADV stock backup only after restoration and module cleanup are verified complete. When any conflict, side-effect, GSD, PPD action, RADV restore, or ACPI/DKMS module cleanup fails, uninstall SHALL report the failure, exit non-zero, and retain the saved state, bundled source, and recovery helper needed for a retry.

#### Scenario: Side-effect restoration fails during uninstall

- **WHEN** uninstall cannot restore a saved refresh, brightness, USB, xray, or PPD action state
- **THEN** uninstall reports the failure, keeps the saved state for retry, and does not delete `/var/lib/tm2119-power` recovery data

#### Scenario: RADV stock restore fails during uninstall

- **WHEN** the RADV helper cannot restore the stock driver or is unavailable while a patched driver is installed
- **THEN** uninstall reports the failure and preserves the stock backup and a working restore path

#### Scenario: ACPI module cleanup fails during uninstall

- **WHEN** DKMS removal or legacy `acpi_call.ko` cleanup fails while automatic or legacy modules are installed
- **THEN** uninstall reports the failure, exits non-zero, and retains the recorded module paths, bundled source, and helper needed for retry

## ADDED Requirements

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
