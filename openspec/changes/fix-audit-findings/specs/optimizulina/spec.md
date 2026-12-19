# Spec Delta

## MODIFIED Requirements

### Requirement: Fullscreen fractional-scaling activation

`game_disable_fractional_scaling` SHALL default to false. When the switch and automatic policy are enabled, the sensor reports a focused fullscreen Optimizulina game, and the display configuration is a single logical monitor containing the built-in panel, the daemon SHALL set that logical-monitor scale to 1 using a non-persistent display configuration, preserving mode, transform, position, and primary status. It SHALL apply on AC and battery only when the current scale is fractional.

#### Scenario: Switch disabled leaves scaling unchanged

- **WHEN** `game_disable_fractional_scaling` is false and a fullscreen Optimizulina game runs
- **THEN** the daemon makes no display-scale change

#### Scenario: Fullscreen game on AC enables scale 1

- **WHEN** the switch is enabled, the laptop is on AC, the current built-in scale is fractional, and a focused fullscreen game is reported
- **THEN** the daemon sets that logical monitor to scale 1 without persisting it and preserves its mode, transform, position, and primary status

#### Scenario: Fullscreen game on battery enables scale 1

- **WHEN** the same conditions hold on battery power
- **THEN** the daemon applies the same scale-1 configuration

#### Scenario: Windowed or unfocused game leaves scaling unchanged

- **WHEN** an Optimizulina game is running windowed or is not focused
- **THEN** the daemon leaves the display scale unchanged

#### Scenario: Integer scale is left unchanged

- **WHEN** the current built-in scale is already an integer value such as 1 or 2
- **THEN** the daemon performs no display-scale change

#### Scenario: Enabling the switch or policy mid-game applies scaling

- **WHEN** a focused fullscreen Optimizulina game is already running and the switch or automatic policy becomes enabled
- **THEN** the daemon applies the scale-1 configuration if the other activation conditions hold

#### Scenario: Startup with a fullscreen game applies scaling

- **WHEN** the daemon starts while a focused fullscreen Optimizulina game is already running and activation conditions hold
- **THEN** the daemon applies the scale-1 configuration

#### Scenario: Multi-monitor configuration leaves scaling unchanged

- **WHEN** the display configuration has more than one logical monitor, or the focused fullscreen game is on an external monitor
- **THEN** Optimizulina may report the game as fullscreen but the daemon makes no scaling change to the built-in panel or other monitors

#### Scenario: Display layout change during fullscreen is re-evaluated

- **WHEN** a focused fullscreen Optimizulina game starts with an external monitor attached (so scaling is skipped) and the display configuration later becomes the single built-in logical monitor while the game remains fullscreen and focused
- **THEN** the daemon re-evaluates at a bounded interval and applies scale 1 without waiting for an unrelated power, profile, or activity event
