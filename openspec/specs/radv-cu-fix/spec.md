# radv-cu-fix Specification

## Purpose

Defines the externally visible contract of `tm2119-cu-fix check|fix|restore` across every installed RADV driver (64-bit and i686): how affected systems are detected, what each command reports, when it exits non-zero, and when rollback to the stock driver is permitted.

## Requirements

### Requirement: check reports every affected driver and fails if any is unpatched

`check` SHALL examine every installed RADV driver, report the status of each, and exit non-zero if the Rembrandt empty-SA1 topology is detected and any driver is not the patched build or its payload is missing.

#### Scenario: affected stock driver reported unhealthy

- **WHEN** `check` runs on a system with the affected topology and an installed stock driver
- **THEN** it reports that driver as bug-present and exits non-zero

#### Scenario: missing payload reported per driver

- **WHEN** `check` runs on an affected system where a driver's patched payload is missing
- **THEN** it reports that driver as not patched due to the missing payload and exits non-zero

#### Scenario: all drivers patched is healthy

- **WHEN** `check` runs on an affected system and every installed driver matches its patched payload
- **THEN** it reports each driver healthy and exits zero

### Requirement: fix fails when any affected driver is skipped

`fix` SHALL exit non-zero when the affected topology is detected and any installed driver is skipped (for example because its patched payload is missing), even if other drivers were patched successfully.

#### Scenario: partial fix is a failure

- **WHEN** `fix` patches the 64-bit driver but skips the i686 driver because its payload is missing
- **THEN** it reports the skip and exits non-zero

#### Scenario: unaffected topology is a no-op success

- **WHEN** `fix` runs on a system without the affected topology
- **THEN** it leaves every driver unchanged and exits zero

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

`restore` SHALL compare hashes: equal to backup means stock is in place; equal to the current or recorded patched payload with a differing backup means rollback; matching neither SHALL be an explicit failure, never a claim of stock. Missing payload plus a driver differing from backup SHALL fail verification.

#### Scenario: stock already in place

- **WHEN** `restore` runs and the installed driver hash equals the backup hash
- **THEN** it reports stock already in place and exits zero for that driver

#### Scenario: patched driver rolled back

- **WHEN** `restore` runs and the installed driver matches the patched payload and a differing backup exists
- **THEN** it installs the backup bytes, verifies the result by hash, and exits zero

#### Scenario: older patched driver is rolled back

- **WHEN** `restore` runs and the installed driver matches a recorded earlier patched payload rather than the current payload
- **THEN** it installs the backup bytes, verifies the result by hash, and exits zero

#### Scenario: missing payload cannot prove stock

- **WHEN** `restore` runs, the patched payload is missing, and the installed driver hash differs from the backup hash
- **THEN** it fails with a message stating stock state cannot be verified

#### Scenario: unknown driver is not claimed stock

- **WHEN** `restore` runs and the installed driver hash matches neither the stock backup nor any recorded patched payload
- **THEN** it reports an unverifiable driver state and exits non-zero instead of claiming stock is in place

### Requirement: nonexistent configured driver is reported as not found

When a driver path is explicitly configured but does not exist, `tm2119-cu-fix` SHALL report it as not found and exit non-zero, rather than reporting it as unpatched.

#### Scenario: check with nonexistent driver

- **WHEN** `check` runs with a configured driver path that does not exist
- **THEN** it reports the driver as not found and exits non-zero without claiming a missing payload is the cause

### Requirement: service start surfaces fix failure

When the power-profile service runs `tm2119-cu-fix fix` before starting, a non-zero exit from `fix` SHALL prevent silent service startup on an affected system; the failure reason SHALL be visible in the service journal.

#### Scenario: missing payload blocks service start loudly

- **WHEN** the service starts on an affected system and `fix` exits non-zero because a payload is missing
- **THEN** service startup fails and the journal shows which payload is missing
