# power-policy-installation Delta

## ADDED Requirements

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
