# activity-power-policy Specification

## Purpose

Defines how the TM2119 power service automatically selects power profiles and manages power-saving side effects from power-source state, manual choices, external PPD holds, low battery, Steam/performance-app activity, while preserving hotkey, GNOME, CLI, OSD, settings, and firmware contracts.

## Requirements

### Requirement: Power-source profile selection

The daemon SHALL select the configured AC profile while line power is online and the configured battery profile while on battery, applying the result to PPD, the firmware path, and the OSD. Defaults SHALL be `balanced` on AC and `power-saver` on battery. When automatic policy is disabled, the daemon SHALL leave the current effective profile unchanged and keep manual controls functional.

#### Scenario: AC defaults to balanced

- **WHEN** the laptop is on AC power with automatic policy enabled and no override active
- **THEN** the daemon selects `balanced`

#### Scenario: Battery defaults to power-saver

- **WHEN** the laptop is running on battery with automatic policy enabled and no override active
- **THEN** the daemon selects `power-saver`

#### Scenario: Power transition updates the base profile

- **WHEN** the power source changes between AC and battery while automatic policy is enabled and no override is active
- **THEN** the daemon applies the base profile for the new power source

#### Scenario: Automatic policy disabled leaves manual control

- **WHEN** automatic policy is disabled while a profile or automatic override is active
- **THEN** the current effective profile is left unchanged, automatic holds and inhibitions are released, managed side effects including `amdgpu_dpm` are restored to their prior/normal state, and Fn+K, Quick Settings, CLI, and OSD keep working

### Requirement: Manual selection is preserved across automatic overrides

An explicit profile selection through Fn+K, GNOME Quick Settings, or the CLI SHALL become the base profile for the current power state, and an EC STNM change without a hotkey SHALL be treated as a manual selection. A game or performance-app override exit SHALL restore the current base profile instead of a saved snapshot.

#### Scenario: Game exit while charging restores balanced

- **WHEN** the laptop is charging with `balanced` as its base profile, a Steam game is active on AC, and the game exits
- **THEN** the daemon restores `balanced`, not `power-saver`

#### Scenario: Manual selection during a game releases the override

- **WHEN** an AC game or performance-app override is active and the user selects `balanced` through GNOME or Fn+K
- **THEN** the daemon accepts `balanced` as the base profile and does not re-apply the AC performance override until the next activation

#### Scenario: Manual selection matching an active hold is recorded

- **WHEN** an AC game holds `performance` and the user selects `performance` through Fn+K or the CLI
- **THEN** the daemon records `performance` as the base profile for the current power state without fighting the hold

### Requirement: Manual selection persistence and precedence

When `remember-user-profile` is enabled the daemon SHALL persist a manual selection as that power state's configured profile; otherwise it SHALL remain until the next power-source transition and survive service restarts while the power source is unchanged. Fn+K and CLI selections SHALL be recorded even when the selected profile already equals the effective held profile; Quick Settings selecting that already-effective profile is a PPD no-op.

#### Scenario: Remembered manual selection persists for the power state

- **WHEN** `remember-user-profile` is enabled and the user selects `balanced` while on AC
- **THEN** subsequent AC selections use `balanced` until the user or a migrated setting changes it

#### Scenario: Unremembered manual selection is temporary

- **WHEN** `remember-user-profile` is disabled, the user selects `balanced` while on battery, and the laptop later switches to AC
- **THEN** the AC base profile follows the configured AC profile

#### Scenario: Unremembered manual selection survives a service restart

- **WHEN** `remember-user-profile` is disabled, the user selects `balanced` while on battery, and the service restarts without a power-source change
- **THEN** `balanced` remains the base profile until the next power-source transition

#### Scenario: Quick Settings selection of an already-effective held profile does not change the base

- **WHEN** an AC game holds `performance` while the base profile is `balanced` and the user selects `performance` in Quick Settings
- **THEN** PPD treats the request as a no-op and the stored base remains `balanced`

### Requirement: Low-battery power-saver override

When automatic policy is enabled, the low-battery rule is enabled, on battery, and the battery percentage is at or below the configured threshold (default 20%), the daemon SHALL override to `power-saver`. The rule SHALL be configurable (enabled and threshold). The override SHALL clear only when AC is connected and SHALL re-arm if the laptop is later unplugged at or below the threshold. GNOME Settings Daemon's low-battery profile automation SHALL be disabled while this service is installed.

#### Scenario: Battery reaches the configured threshold on battery

- **WHEN** the laptop is on battery and reaches at or below the configured threshold with no game active
- **THEN** the daemon selects `power-saver` regardless of the AC base profile

#### Scenario: Disabled low-battery rule does not override

- **WHEN** the low-battery rule is disabled and the laptop is on battery at or below the threshold
- **THEN** the daemon uses the configured battery base profile

#### Scenario: AC connection clears the low-battery override

- **WHEN** AC is connected while the low-battery override is active
- **THEN** the daemon clears the override and evaluates the AC policy

#### Scenario: Unplugging at or below the threshold re-arms the override

- **WHEN** the low-battery override was cleared by AC, the battery remains at or below the configured threshold, and AC is disconnected
- **THEN** the daemon applies `power-saver` again

### Requirement: Low-battery interaction with games

At or below the low-battery threshold during an active Optimizulina game on battery, the daemon SHALL leave the running profile unchanged and SHOW a single OSD warning through the extension's `ShowWarning(title, body)` method. After the game exits it SHALL apply `power-saver` if still at or below the threshold unless the user manually selected another profile during that discharge. The warn-then-apply game behavior is fixed and SHALL NOT be user-configurable.

#### Scenario: Low battery during a game warns only

- **WHEN** an Optimizulina game is active on battery and the battery reaches the configured threshold
- **THEN** the daemon leaves the game/base profile unchanged and shows a single OSD warning via `ShowWarning`

#### Scenario: Power-saver applies after game exit

- **WHEN** the game exits while battery is still at or below 20% and no manual choice was made during that discharge
- **THEN** the daemon applies `power-saver`

### Requirement: Manual choice during low-battery override

An explicit manual profile selection at or below the low-battery threshold on battery SHALL win for the rest of that discharge. The low-battery override SHALL re-arm only after AC has been connected and the laptop is later unplugged at or below the threshold.

#### Scenario: Manual choice wins for the current discharge

- **WHEN** the battery is at or below the configured threshold on battery and the user selects `balanced`
- **THEN** the daemon allows `balanced` until AC is connected and later unplugged at or below the configured threshold

#### Scenario: Re-arm after AC cycle

- **WHEN** the user selected `balanced` during low battery, later connected AC, and then disconnected AC while still at or below the configured threshold
- **THEN** the daemon reapplies `power-saver`

### Requirement: PPD holds from other programs are respected

When PPD's effective `ActiveProfile` changes because of a hold owned by another program, the daemon SHALL apply and announce that effective profile without releasing that hold or recording it as a manual choice. A `power-saver` hold SHALL take precedence over a `performance` hold; when all holds are released, the appropriate base or activity profile SHALL be restored.

#### Scenario: External power-saver hold overrides game performance

- **WHEN** an AC game hold is active and another program holds `power-saver`
- **THEN** the effective profile is `power-saver` and the daemon applies it

#### Scenario: External hold release resumes activity profile

- **WHEN** the external hold is released while the game is still active
- **THEN** the effective profile returns to the game's `performance` hold

#### Scenario: External hold is not treated as a manual choice

- **WHEN** an external hold changes the active profile and is later released
- **THEN** the daemon restores the previously selected base or activity profile rather than replacing the user's base choice

### Requirement: Game idle inhibition

While an Optimizulina game is active, the daemon SHALL inhibit both desktop idle and screensaver actions for the active desktop user and SHALL release the inhibition when activity ends or the daemon stops. If inhibition interfaces are unavailable, the daemon SHALL log a warning and continue profile switching.

#### Scenario: Game start inhibits idle and screensaver

- **WHEN** an Optimizulina game becomes active for a logged-in desktop user
- **THEN** the daemon acquires both idle and screensaver inhibitions for that user

#### Scenario: Game exit releases inhibitions

- **WHEN** the last game process exits and the grace period expires
- **THEN** the daemon releases both inhibitions

#### Scenario: Inhibition failure does not block policy

- **WHEN** neither session nor logind inhibition is available
- **THEN** the daemon logs the failure and still applies the applicable game policy

### Requirement: Event-driven profile and power-source synchronization

The daemon SHALL react to PPD and UPower changes through D-Bus signals without spawning a helper or calling ACPI on every idle poll, and SHALL keep only the EC STNM polling needed for EC-only changes. Bounded fullscreen-sensor polling is permitted only while an Optimizulina game is active, regardless of the scaling switch, and stops when the game ends or automatic policy is disabled; sensor calls SHALL time out quickly. Unchanged state SHALL NOT reapply profiles or announce twice.

#### Scenario: Idle daemon does not spawn polling helpers

- **WHEN** the system state is unchanged while idle
- **THEN** the daemon does not spawn `gdbus` or call ACPI every 0.5 s

#### Scenario: Power-source D-Bus signal triggers immediate policy evaluation

- **WHEN** UPower reports an AC or battery transition
- **THEN** the daemon evaluates and applies the new policy without waiting for a slow poll interval

#### Scenario: EC-only change is still detected

- **WHEN** the firmware STNM changes without a handled hotkey event
- **THEN** the daemon detects the change through its polling path, treats it as a manual selection for the current power state, sets GNOME to the matching profile, applies it, and shows its OSD once

#### Scenario: Active-game fullscreen polling is bounded

- **WHEN** an Optimizulina game is active, with the scaling switch either enabled or disabled
- **THEN** the daemon may poll the fullscreen sensor at a bounded interval and stops polling when the game ends or automatic policy is disabled

#### Scenario: A hung sensor does not block policy switching

- **WHEN** the fullscreen sensor or desktop helper does not answer during a poll
- **THEN** the call times out within a short bound, the daemon logs the failure, and power-source/profile handling continues without waiting for the stuck call

### Requirement: Performance-apps override

When one or more configured desktop application IDs are running, the daemon SHALL hold `performance` through PPD on AC and SHALL leave the battery base or manual profile unchanged on battery. An empty list SHALL disable this override. Detection SHALL match exact desktop application IDs against systemd user app-slice scope names (including Flatpak and GNOME-launched apps), using `.desktop` metadata only to resolve IDs, and SHALL NOT rely on `.desktop` `Exec` basenames.

#### Scenario: Performance app on AC selects performance

- **WHEN** a configured performance app is running on AC and no higher-precedence override is active
- **THEN** the daemon holds `performance`

#### Scenario: Flatpak performance app is detected by app ID

- **WHEN** a configured Flatpak application ID is running in its systemd app scope on AC
- **THEN** the daemon holds `performance` without matching unrelated Flatpak processes

#### Scenario: Performance app on battery does not force a change

- **WHEN** a configured performance app is running on battery with a `power-saver` or manual `balanced` profile active
- **THEN** the daemon leaves that profile in effect

#### Scenario: Empty list has no effect

- **WHEN** the performance-apps list is empty and an unrelated application is running
- **THEN** the daemon uses the normal power-source base profile

### Requirement: Managed side-effect power settings

When automatic policy is enabled, the daemon SHALL manage the configured battery side effects and restore them on AC, automatic-policy disable, service stop, and uninstall: 60 Hz display refresh (opt-in, default off), brightness cap (default off), USB autosuspend whitelist, slowed `xray-failover.timer` (default 30 s on battery), and the PPD `amdgpu_dpm` action (opt-in, default off). Side-effect failures SHALL be logged without blocking profile switching.

#### Scenario: Battery switches refresh to 60 Hz

- **WHEN** the laptop moves to battery with refresh management enabled and a 60 Hz mode for the built-in panel
- **THEN** the daemon applies 60 Hz while preserving resolution, scale, and transform and restores the prior mode on AC

#### Scenario: Brightness cap is opt-in

- **WHEN** the brightness cap is disabled
- **THEN** changing power source does not modify display brightness

#### Scenario: Enabled brightness cap applies on battery

- **WHEN** the brightness cap is enabled and battery brightness exceeds the configured cap
- **THEN** the daemon caps brightness on battery and restores the prior brightness on AC

#### Scenario: Safe USB devices autosuspend on battery

- **WHEN** on battery, a configured default USB device such as the Logitech receiver behind an active hub or the SD card reader is present
- **THEN** the daemon enables autosuspend for that device without suspending hubs, the AV adapter, or unlisted devices, and restores the recorded power-control state on AC

#### Scenario: Xray timer slows on battery

- **WHEN** the `xray-failover.timer` unit exists and the laptop moves to battery
- **THEN** the daemon applies the configured 30 s timer interval through a persistent override without modifying the base timer, and removes the override on AC

#### Scenario: Side-effect failure does not block profile switching

- **WHEN** a display, USB, or timer interface is missing or an operation fails
- **THEN** the daemon logs the failure and still applies the applicable power profile

### Requirement: Side-effect restoration on stop and uninstall

The daemon SHALL install signal handlers that restore managed side effects on service stop; uninstall SHALL restore side effects directly from saved runtime state even when the service is already stopped. `amdgpu_dpm` SHALL be restored to its recorded prior state whenever automatic policy or the action toggle is disabled and reasserted when enabled, and fullscreen fractional scaling SHALL be restored from saved state on stop and uninstall.

#### Scenario: Service stop restores managed side effects

- **WHEN** the service receives a stop signal while battery or fullscreen scaling side effects are active
- **THEN** refresh, brightness, USB power-control states, the xray override, `amdgpu_dpm` state, fullscreen scaling state, holds, and inhibitions are restored or released

#### Scenario: amdgpu_dpm follows policy and master toggles

- **WHEN** automatic policy and the `amdgpu_dpm` toggle are enabled
- **THEN** `amdgpu_dpm` is enabled in PPD; when automatic policy or the toggle is disabled the recorded prior action state is restored, and when re-enabled it is reasserted without requiring reinstall

### Requirement: GPU DPM level reset on action disable

When disabling a previously enabled `amdgpu_dpm` action, the daemon SHALL restore a forced `low` GPU DPM level to `auto` so the inactive PPD action does not leave GPU clocks pinned.

#### Scenario: Disabling action releases low GPU clocks

- **WHEN** the daemon disables a previously enabled `amdgpu_dpm` action while `power_dpm_force_performance_level` is `low`
- **THEN** it writes `auto` to that sysfs attribute

### Requirement: Extension settings UI

The `xiaomi-power-osd@mhe10` extension SHALL provide a settings UI exposing all policy settings, current status, and a master automatic-policy toggle. Changes SHALL be validated, persist in system policy config, and take effect live without restarting the service. Fixed game AC and low-battery game behavior SHALL NOT be exposed as configurable.

#### Scenario: Settings UI edits apply live

- **WHEN** the user changes the AC default profile, refresh toggle, or `amdgpu_dpm` toggle in the extension settings UI
- **THEN** the daemon persists the value and reconciles the active policy without a service restart

#### Scenario: Invalid setting is rejected

- **WHEN** a setting outside its allowed values is submitted
- **THEN** the daemon rejects it and the UI reports the error without changing active policy

#### Scenario: Master toggle disables automation

- **WHEN** the user turns off automatic policy in the settings UI
- **THEN** the current effective profile is left unchanged, automatic holds/inhibitions are released, managed side effects including `amdgpu_dpm` are restored to their prior/normal state, and manual profile controls and OSD remain functional

### Requirement: Exposed policy settings

The settings UI SHALL expose the master automatic-policy toggle, AC/battery defaults, `remember-user-profile`, performance-apps list, low-battery enable/threshold/manual rule, refresh 60 Hz, brightness cap, USB autosuspend whitelist, xray timer, idle inhibition, the `amdgpu_dpm` action toggle, and the `game_disable_fractional_scaling` fullscreen fractional-scaling switch (default off).

#### Scenario: Policy settings are exposed

- **WHEN** the extension settings UI opens
- **THEN** it presents all listed settings and the current status from the daemon

### Requirement: OSD warnings and notifications

The extension SHALL expose a `ShowWarning(title, body)` D-Bus method alongside the unchanged `ShowProfile` method for low-battery warnings. The extension and service SHALL use OSD messages only and SHALL NOT emit desktop notifications.

#### Scenario: Low-battery warning uses ShowWarning OSD

- **WHEN** the daemon shows a low-battery warning during a game
- **THEN** it calls the extension's `ShowWarning(title, body)` method and the extension displays an OSD message without a desktop notification

#### Scenario: No desktop notifications

- **WHEN** a profile changes automatically or a low-battery warning is shown
- **THEN** the response uses the OSD only and emits no desktop notification

### Requirement: Status and user-interface continuity

`tm2119-power-profile status` SHALL report the existing GNOME, EC, DPTC, and EPP state plus power source, base profile, active policy source, low-battery/activity state, Optimizulina active/fullscreen and game-scope/app-ID state, fullscreen fractional-scaling state, and managed side-effect state. Fn+K, Quick Settings, CLI, and OSD behavior SHALL remain compatible, and automatic profile transitions SHALL be announced once without duplicate OSD messages.

#### Scenario: Status shows policy and side-effect state

- **WHEN** the user runs `tm2119-power-profile status`
- **THEN** the output includes the GNOME profile, EC STNM, DPTC, CPU EPP, power source, base profile, active policy source, Optimizulina active/fullscreen and game state, performance-app activity, low-battery state, fullscreen fractional-scaling state, and refresh/brightness/USB/xray/`amdgpu_dpm` state

#### Scenario: Automatic transition announces once

- **WHEN** the daemon changes the effective profile for a policy reason
- **THEN** the hardware is applied once and the OSD is shown once for that transition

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

Display refresh management SHALL parse only the built-in monitor's mode data and the logical monitor containing that connector, and every `gdctl set` it emits SHALL re-include all other logical monitors and connectors unchanged, so external monitors cannot alter the selected connector, mode, scale, or layout.

#### Scenario: External monitor is attached

- **WHEN** `gdctl` output contains the built-in display plus an external monitor
- **THEN** refresh management uses the built-in display's current mode, candidate modes, and logical-monitor layout only, and re-emits the external logical monitor unchanged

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

### Requirement: Optimizulina game activity on AC only

While an Optimizulina game is active on AC, the daemon SHALL hold `performance` through PPD so it overrides the base profile. On battery the daemon SHALL NOT force a profile change for a game and SHALL preserve the current base or manual profile. The daemon SHALL ignore Steam client, Steam helper, Proton and ProtonFixes helper, launcher helper, DSH, and other non-game scopes and SHALL keep an AC hold through the existing grace period.

#### Scenario: Game starts on AC with performance

- **WHEN** an Optimizulina game starts on AC and no higher-precedence override is active
- **THEN** the daemon makes `performance` the effective PPD profile, applies it to hardware/OSD, and inhibits idle/screensaver

#### Scenario: Game starts on battery without changing the profile

- **WHEN** an Optimizulina game starts while on battery with `power-saver` or a manual `balanced` profile active
- **THEN** the daemon leaves that profile in effect

#### Scenario: Unplugging during a game returns to battery base

- **WHEN** a game is running on AC with the performance hold and AC is disconnected
- **THEN** the daemon releases the AC game hold and applies the battery base or manual profile

#### Scenario: Plugging AC during a game raises performance

- **WHEN** a game is already running on battery and AC is connected
- **THEN** the daemon applies the AC game performance hold

#### Scenario: Game exit returns to base profile

- **WHEN** the last process of a game exits and the grace period expires on AC
- **THEN** the daemon restores the current AC base profile

#### Scenario: Steam client alone is not a game

- **WHEN** Steam, `steamwebhelper`, Proton or ProtonFixes helpers, launcher helpers, and DSH subprocesses are running with no game active
- **THEN** the daemon does not hold `performance`

#### Scenario: Brief process handoff does not flicker profiles

- **WHEN** one game process exits and a replacement game process appears within the grace period
- **THEN** the AC performance hold remains active without a return to the base profile

#### Scenario: Launcher or Wine game holds performance on AC

- **WHEN** a Lutris, Heroic, Bottles, Gamescope, or Wine/Proton game becomes active on AC and no higher-precedence override is active
- **THEN** the daemon holds `performance` and inhibits idle/screensaver
