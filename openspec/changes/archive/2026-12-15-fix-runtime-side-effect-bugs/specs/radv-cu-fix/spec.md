# Spec Delta

## MODIFIED Requirements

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
