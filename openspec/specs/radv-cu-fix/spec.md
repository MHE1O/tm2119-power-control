# radv-cu-fix Specification

## Purpose

Defines the externally visible contract of `tm2119-cu-fix check|fix|restore` across every installed RADV driver (64-bit and i686): how affected systems are detected, what each command reports, when it exits non-zero, and when rollback to the stock driver is permitted.

## Requirements

### Requirement: check reports every affected driver and fails if any is unpatched

`check` SHALL classify each installed RADV driver path independently as upstream-fixed only via dynamic active-loader evidence, a recorded fixed-driver hash, or package-sibling evidence (fixed 64-bit live probe plus an unmodified 32-bit driver from the same package build/source). It SHALL exit non-zero on affected systems when any path is neither verified fixed nor matching a legacy payload, or its required payload is missing.

#### Scenario: affected stock driver reported unhealthy

- **WHEN** `check` runs on a system with the affected topology and an installed stock driver that lacks the upstream fix
- **THEN** it reports that driver as bug-present and exits non-zero

#### Scenario: missing payload reported per driver

- **WHEN** `check` runs on an affected system where an unfixed driver's custom payload is missing and the driver is not upstream-fixed
- **THEN** it reports that driver as not patched due to the missing payload and exits non-zero

#### Scenario: all drivers patched is healthy

- **WHEN** `check` runs on an affected system and every installed driver path is either verified upstream-fixed or matches its custom patched payload
- **THEN** it reports each driver healthy and exits zero

#### Scenario: upstream-fixed driver is healthy without payload

- **WHEN** `check` runs on Rembrandt and an installed driver path is verified upstream-fixed while no custom payload exists
- **THEN** it reports that driver healthy and exits zero without requiring or installing a custom payload

#### Scenario: mixed fixed and unfixed architectures are not all healthy

- **WHEN** the 64-bit driver is verified upstream-fixed while the installed i686 driver is still unfixed and not legacy-patched and not verified by package-sibling evidence
- **THEN** `check` reports the i686 driver unhealthy and exits non-zero rather than treating the system as fixed

#### Scenario: updated same-package 32-bit sibling is healthy

- **WHEN** `check` runs on an affected system where the 64-bit driver passes the live fixed-behavior probe and the installed i686 driver is an unmodified package-owned file from the same package build/source as the 64-bit driver, but the recorded manifest hash is from an earlier package build
- **THEN** `check` reports the i686 driver healthy and exits zero without requiring a legacy payload or a matching manifest entry

#### Scenario: mismatched or modified 32-bit sibling is unhealthy

- **WHEN** the i686 driver's package build/source differs from the 64-bit driver's, the installed file does not match its package payload, package ownership cannot be verified, or the 64-bit driver is not dynamically proven fixed
- **THEN** `check` reports the i686 driver unhealthy and exits non-zero

### Requirement: fix fails when any affected driver is skipped

`fix` SHALL evaluate each installed RADV driver path independently and leave verified upstream-fixed paths untouched with success. It SHALL atomically record or refresh verified hashes in the fixed-driver manifest. It SHALL exit non-zero when any affected path remains unfixed, unverified, or skipped, and SHALL NOT replace an upstream-fixed driver with a custom payload.

#### Scenario: partial fix is a failure

- **WHEN** `fix` encounters a legacy 64-bit driver that can be patched but an i686 driver is not yet upstream-fixed and has no payload
- **THEN** it reports the skipped i686 driver and exits non-zero

#### Scenario: unaffected topology is a no-op success

- **WHEN** `fix` runs on a system without the affected topology
- **THEN** it leaves every driver unchanged and exits zero

#### Scenario: upstream-fixed driver is a no-op success

- **WHEN** `fix` runs on an affected system whose installed drivers are verified upstream-fixed
- **THEN** it leaves every driver unchanged and exits zero even when no custom payload is available

#### Scenario: mixed architecture fix fails until all paths are fixed

- **WHEN** one installed architecture is upstream-fixed while the other is unfixed or unverified
- **THEN** `fix` exits non-zero and reports the remaining architecture instead of reporting success

#### Scenario: Mesa package update refreshes hash and succeeds

- **WHEN** `fix` runs after a distribution Mesa package update replaced both installed driver files with a fixed same-package build, the 64-bit probe is fixed, the manifest hash is from the earlier build, and no legacy payload exists
- **THEN** it verifies both paths, atomically records the current hashes, reports both healthy, and exits zero without modifying the driver files

#### Scenario: manifest refresh failure is reported

- **WHEN** driver verification succeeds but the fixed-driver manifest cannot be written
- **THEN** `fix` reports the failure and exits non-zero rather than claiming the recorded state was updated

### Requirement: fix backs up stock before replacing and verifies after

Before replacing a driver, `fix` SHALL save its stock backup and verify the installed driver matches the patched payload. It SHALL record each installed payload hash, preserve the stock backup when upgrading a recorded patched build, and refuse unknown driver states without overwriting the backup.

#### Scenario: backup and verification on patch

- **WHEN** `fix` installs a patched driver over a stock driver
- **THEN** the backup holds the previous stock bytes and the installed driver is verified against the payload

#### Scenario: payload upgrade preserves the original stock backup

- **WHEN** `fix` installs a new patched payload over a driver matching the previously recorded patched hash
- **THEN** it keeps the existing stock backup, installs the new payload, and updates the recorded patched hash

#### Scenario: unknown driver state does not poison the backup

- **WHEN** the current driver matches neither the stock backup nor the recorded patched hash
- **THEN** `fix` refuses to overwrite the stock backup and reports an unverifiable driver state

### Requirement: restore only claims stock when verified by hash

`restore` SHALL leave upstream-fixed paths untouched whether verified by dynamic evidence, recorded hash, or package-sibling evidence. For legacy patched paths it SHALL compare hashes: equal to backup means stock; matching current or recorded patched payload with differing backup means rollback; matching neither SHALL fail explicitly, never claim stock. Missing payload with a differing driver SHALL fail verification.

#### Scenario: stock already in place

- **WHEN** `restore` runs and the installed driver hash equals the backup hash
- **THEN** it reports stock already in place and exits zero for that driver

#### Scenario: patched driver rolled back

- **WHEN** `restore` runs and the installed driver matches the legacy patched payload and a differing backup exists
- **THEN** it installs the backup bytes, verifies the result by hash, and exits zero

#### Scenario: older patched driver is rolled back

- **WHEN** `restore` runs and the installed driver matches a recorded earlier patched payload rather than the current payload
- **THEN** it installs the backup bytes, verifies the result by hash, and exits zero

#### Scenario: missing payload cannot prove stock

- **WHEN** `restore` runs, the patched payload is missing, and the installed driver is not upstream-fixed and its hash differs from the backup hash
- **THEN** it fails with a message stating stock state cannot be verified

#### Scenario: unknown driver is not claimed stock

- **WHEN** `restore` runs and the installed driver is not upstream-fixed and matches neither the stock backup nor any recorded patched payload
- **THEN** it reports an unverifiable driver state and exits non-zero instead of claiming stock is in place

#### Scenario: upstream-fixed driver is not rolled back

- **WHEN** `restore` runs and the installed driver is verified upstream-fixed, even when an old pre-fix backup exists
- **THEN** it leaves the upstream-fixed driver untouched, reports no rollback needed, and exits zero

#### Scenario: updated package-sibling driver is not rolled back

- **WHEN** `restore` runs after a distribution Mesa update replaced both drivers with a fixed same-package build and the recorded hash is stale
- **THEN** both paths are treated as verified upstream-fixed, left untouched, and reported as no rollback needed

#### Scenario: mixed architectures are restored independently

- **WHEN** one installed driver path is verified upstream-fixed and another is a legacy patched driver
- **THEN** `restore` leaves the fixed path untouched and handles the legacy path by its own hash and backup state

### Requirement: nonexistent configured driver is reported as not found

When a driver path is explicitly configured but does not exist, `tm2119-cu-fix` SHALL report it as not found and exit non-zero, rather than reporting it as unpatched.

#### Scenario: check with nonexistent driver

- **WHEN** `check` runs with a configured driver path that does not exist
- **THEN** it reports the driver as not found and exits non-zero without claiming a missing payload is the cause

### Requirement: service start surfaces fix failure

The power-profile service SHALL run `tm2119-cu-fix fix` before starting the daemon, but a non-zero exit SHALL NOT prevent daemon startup. Verified-fixed paths SHALL start without a custom payload. The RADV failure reason SHALL be visible in the service journal, and `tm2119-cu-fix check` SHALL still report unhealthy paths and exit non-zero.

#### Scenario: missing payload blocks service start loudly

- **WHEN** the service starts on an affected system with an unfixed driver and `fix` exits non-zero because a payload is missing
- **THEN** the power-policy daemon starts and the journal shows which payload is missing

#### Scenario: upstream-fixed driver allows service start

- **WHEN** the service starts on an affected system whose installed driver paths are verified upstream-fixed
- **THEN** service startup proceeds without requiring a custom payload

#### Scenario: mixed architecture blocks startup loudly

- **WHEN** the service starts with one architecture verified upstream-fixed and another architecture unfixed or unverified
- **THEN** the power-policy daemon starts, the journal identifies the unhealthy driver path, and `tm2119-cu-fix check` still exits non-zero

### Requirement: legacy RADV artifacts retire only after all paths are fixed

Once every installed RADV driver path is verified upstream-fixed, maintenance flows SHALL remove legacy custom payloads, pre-fix stock backups, manifest state, and legacy Vulkan override files without replacing the fixed drivers. If any installed path is not fixed, shared legacy recovery artifacts SHALL be preserved. If retirement fails, recovery state SHALL be preserved and the failure reported.

#### Scenario: legacy artifacts and overrides are retired after all drivers are fixed

- **WHEN** an upgrade or cleanup verifies every installed RADV driver path as upstream-fixed on an affected system
- **THEN** old custom payloads, pre-fix backups, manifest state, `/etc/environment.d/90-tm2119-radv.conf`, `/etc/profile.d/tm2119-radv.sh`, and `/usr/local/share/vulkan/icd.d/tm2119_radeon_icd.x86_64.json` are removed while the fixed drivers remain unchanged

#### Scenario: partial fixed state defers shared artifact retirement

- **WHEN** one installed driver path is verified upstream-fixed while another path is still legacy-patched or unfixed
- **THEN** shared legacy payload, backup, and manifest artifacts are retained for recovery and the remaining unhealthy path is reported

#### Scenario: retirement failure preserves recovery state

- **WHEN** legacy backup, payload, manifest, or override cleanup fails
- **THEN** the failure is reported, the recovery state is preserved for retry, and the fixed drivers remain untouched
