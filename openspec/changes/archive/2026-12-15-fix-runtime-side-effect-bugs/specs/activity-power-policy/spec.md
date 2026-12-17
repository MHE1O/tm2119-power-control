# Spec Delta

## ADDED Requirements

### Requirement: PPD recovery does not corrupt policy state

After a failed PPD state refresh, the daemon SHALL NOT mutate PPD state or treat subsequent PPD changes as GNOME manual selections until fresh PPD state has been read and its reconciliation baselines resynchronised. PPD disappearance SHALL clear cached hold state and mark PPD unavailable, and a successful reconcile SHALL clear any previous error.

#### Scenario: PPD refresh failure then recovery

- **WHEN** a PPD refresh fails during a reconcile and a later refresh succeeds
- **THEN** the daemon does not record its own hold or profile write as a manual GNOME selection and resumes normal policy evaluation

#### Scenario: PPD bus owner disappears

- **WHEN** PPD stops and its D-Bus owner disappears
- **THEN** the daemon reports PPD unavailable, clears cached own/external hold state, and reconciles when PPD returns

#### Scenario: Successful reconcile clears last error

- **WHEN** a PPD or hardware operation failed previously and a later reconcile succeeds
- **THEN** status no longer reports the stale `last_error`

### Requirement: Own PPD hold is released before clearing tracking

When a manual profile change requires releasing the daemon's own PPD hold, the daemon SHALL issue the release while it still has the hold identity and SHALL NOT clear hold tracking or report success unless the release succeeded.

#### Scenario: GNOME manual change during an active hold

- **WHEN** the daemon's own hold is still present and a GNOME manual profile change requires releasing it
- **THEN** the daemon releases the hold and updates tracking only after the release is confirmed

### Requirement: UPower and PPD events remain observable

The daemon SHALL register PPD and UPower signal receivers before its initial reconciliation, SHALL refresh UPower state and subscribe newly appeared line-power device paths after UPower restarts or changes owners, and SHALL reconcile on those events.

#### Scenario: UPower starts or restarts after the daemon

- **WHEN** UPower acquires its bus name or reappears after a restart
- **THEN** the daemon refreshes UPower state, subscribes new line-power paths, and reconciles power-source policy

#### Scenario: AC change occurs during startup

- **WHEN** UPower reports a power-source change while initial reconciliation is in progress
- **THEN** the daemon receives the signal and reconciles against the latest AC/battery state

### Requirement: CLI profile selection does not bypass daemon errors

The CLI SHALL fall back to writing PPD directly only when the daemon service is genuinely absent. Authorization, validation, and daemon-side errors SHALL be reported to the caller without mutating PPD outside the daemon.

#### Scenario: Daemon rejects selection

- **WHEN** the running daemon returns an authorization or validation error for a CLI profile selection
- **THEN** the CLI reports the error and leaves PPD unchanged

#### Scenario: Daemon is not running

- **WHEN** no daemon owns the policy service and the user selects a profile
- **THEN** the CLI falls back to setting PPD directly as before

### Requirement: First successful EC read recovers startup state

When the daemon could not read the EC STNM during startup and a later poll succeeds for the first time, the daemon SHALL reconcile policy using the newly observed firmware state instead of only recording it.

#### Scenario: EC becomes readable after startup

- **WHEN** startup STNM read failed and the first later poll returns a supported STNM
- **THEN** the daemon updates its effective profile baseline and reconciles the configured policy

### Requirement: Display refresh parsing is scoped to the built-in panel

Display refresh management SHALL parse only the built-in monitor's mode data and the logical monitor containing that connector, so external monitors cannot alter the selected connector, mode, or layout.

#### Scenario: External monitor is attached

- **WHEN** `gdctl` output contains the built-in display plus an external monitor
- **THEN** refresh management uses the built-in display's current mode, candidate modes, and logical-monitor layout only

### Requirement: Side-effect failures remain pending until verified

Side-effect controllers SHALL mark failures as pending with an error instead of settling, including brightness read failures, Xray timer command/removal failures, and USB entries whose device identity no longer matches. Xray management SHALL distinguish a confirmed missing unit from a command failure and SHALL recheck a cached active override when the base timer may have disappeared.

#### Scenario: Xray base timer is removed while on battery

- **WHEN** a battery xray override is active and the base timer is later removed or masked
- **THEN** the daemon removes the stale override and does not report the override as active

#### Scenario: Transient systemctl failure

- **WHEN** checking the xray timer fails to execute or times out
- **THEN** the daemon keeps pending/error state and retries instead of treating the timer as absent

#### Scenario: USB device is replaced at the same port

- **WHEN** a recorded USB device is replaced by a different whitelisted device at the same sysfs name
- **THEN** the new device is recorded with its own original power-control value before being suspended

### Requirement: PPD action prior state is durable before mutation

Before changing the PPD `amdgpu_dpm` action state, the daemon SHALL durably record the original action state. If recording fails, it SHALL leave the action unchanged and retry later.

#### Scenario: Prior-state store write fails

- **WHEN** saving the initial `amdgpu_dpm` prior state fails
- **THEN** the daemon does not toggle the action and reports a pending error

### Requirement: Extension settings UI does not silently drop edits

When the preferences UI cannot load policy, user edits SHALL NOT appear silently accepted. The UI SHALL show an error and revert or reload the affected controls. Entry descriptions SHALL be displayed as guidance rather than used as actual values.

#### Scenario: Policy API unavailable in preferences

- **WHEN** the preferences UI cannot read policy and the user changes a control
- **THEN** the UI reports the failure and does not leave the changed value presented as saved

#### Scenario: Empty entry list is shown

- **WHEN** the preferences UI loads an empty list setting successfully
- **THEN** the entry is empty and its guidance text appears as descriptive text, not as an editable value
