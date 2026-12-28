# power-policy-installation Delta

## MODIFIED Requirements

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
