# Spec Delta

## REMOVED Requirements

### Requirement: Steam game activity on AC only

**Reason**: The unified Optimizulina game set broadens the AC performance hold beyond Steam-only detection and shares one game definition across holds, low-battery behavior, inhibition, dmem, and scaling.

**Migration**: Use `Optimizulina game activity on AC only`; its scenarios preserve the Steam behavior and helper exclusions while adding launcher and Wine/Proton games.

## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: Low-battery interaction with games

At or below the low-battery threshold during an active Optimizulina game on battery, the daemon SHALL leave the running profile unchanged and SHOW a single OSD warning through the extension's `ShowWarning(title, body)` method. After the game exits it SHALL apply `power-saver` if still at or below the threshold unless the user manually selected another profile during that discharge. The warn-then-apply game behavior is fixed and SHALL NOT be user-configurable.

#### Scenario: Low battery during a game warns only

- **WHEN** an Optimizulina game is active on battery and the battery reaches the configured threshold
- **THEN** the daemon leaves the game/base profile unchanged and shows a single OSD warning via `ShowWarning`

#### Scenario: Power-saver applies after game exit

- **WHEN** the game exits while battery is still at or below 20% and no manual choice was made during that discharge
- **THEN** the daemon applies `power-saver`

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

### Requirement: Side-effect restoration on stop and uninstall

The daemon SHALL install signal handlers that restore managed side effects on service stop; uninstall SHALL restore side effects directly from saved runtime state even when the service is already stopped. `amdgpu_dpm` SHALL be restored to its recorded prior state whenever automatic policy or the action toggle is disabled and reasserted when enabled, and fullscreen fractional scaling SHALL be restored from saved state on stop and uninstall.

#### Scenario: Service stop restores managed side effects

- **WHEN** the service receives a stop signal while battery or fullscreen scaling side effects are active
- **THEN** refresh, brightness, USB power-control states, the xray override, `amdgpu_dpm` state, fullscreen scaling state, holds, and inhibitions are restored or released

#### Scenario: amdgpu_dpm follows policy and master toggles

- **WHEN** automatic policy and the `amdgpu_dpm` toggle are enabled
- **THEN** `amdgpu_dpm` is enabled in PPD; when automatic policy or the toggle is disabled the recorded prior action state is restored, and when re-enabled it is reasserted without requiring reinstall

### Requirement: Display refresh parsing is scoped to the built-in panel

Display refresh management SHALL parse only the built-in monitor's mode data and the logical monitor containing that connector, and every `gdctl set` it emits SHALL re-include all other logical monitors and connectors unchanged, so external monitors cannot alter the selected connector, mode, scale, or layout.

#### Scenario: External monitor is attached

- **WHEN** `gdctl` output contains the built-in display plus an external monitor
- **THEN** refresh management uses the built-in display's current mode, candidate modes, and logical-monitor layout only, and re-emits the external logical monitor unchanged


### Requirement: Exposed policy settings

The settings UI SHALL expose the master automatic-policy toggle, AC/battery defaults, `remember-user-profile`, performance-apps list, low-battery enable/threshold/manual rule, refresh 60 Hz, brightness cap, USB autosuspend whitelist, xray timer, idle inhibition, the `amdgpu_dpm` action toggle, and the `game_disable_fractional_scaling` fullscreen fractional-scaling switch (default off).

#### Scenario: Policy settings are exposed

- **WHEN** the extension settings UI opens
- **THEN** it presents all listed settings and the current status from the daemon

### Requirement: Status and user-interface continuity

`tm2119-power-profile status` SHALL report the existing GNOME, EC, DPTC, and EPP state plus power source, base profile, active policy source, low-battery/activity state, Optimizulina active/fullscreen and game-scope/app-ID state, fullscreen fractional-scaling state, and managed side-effect state. Fn+K, Quick Settings, CLI, and OSD behavior SHALL remain compatible, and automatic profile transitions SHALL be announced once without duplicate OSD messages.

#### Scenario: Status shows policy and side-effect state

- **WHEN** the user runs `tm2119-power-profile status`
- **THEN** the output includes the GNOME profile, EC STNM, DPTC, CPU EPP, power source, base profile, active policy source, Optimizulina active/fullscreen and game state, performance-app activity, low-battery state, fullscreen fractional-scaling state, and refresh/brightness/USB/xray/`amdgpu_dpm` state

#### Scenario: Automatic transition announces once

- **WHEN** the daemon changes the effective profile for a policy reason
- **THEN** the hardware is applied once and the OSD is shown once for that transition
