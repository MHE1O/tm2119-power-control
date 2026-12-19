# Spec Delta

## ADDED Requirements

### Requirement: Display configuration writes preserve color mode and RGB range

The daemon SHALL preserve every monitor's color mode (including `bt2100` HDR) and RGB range whenever a complete `gdctl set` configuration is emitted for fullscreen fractional-scaling changes or 60 Hz refresh changes, re-emitting those properties alongside mode, scale, transform, position, and primary status. Restoring scale or refresh mode SHALL retain the current color mode and RGB range.

#### Scenario: HDR color mode is preserved when scaling applies

- **WHEN** the built-in monitor is in `bt2100` color mode with RGB range `auto`, a fullscreen Optimizulina game is active, and the daemon applies scale `1`
- **THEN** the emitted configuration includes `bt2100` color mode and `auto` RGB range, and `gdctl` still reports `color-mode bt2100`

#### Scenario: HDR color mode is preserved when scaling restores

- **WHEN** scale `1` was applied while the built-in monitor was in `bt2100` color mode and the daemon restores the saved fractional scale
- **THEN** the restored configuration keeps `bt2100` color mode and the RGB range while restoring the prior scale

#### Scenario: HDR color mode is preserved across 60 Hz refresh apply and restore

- **WHEN** the 60 Hz refresh side effect switches the built-in monitor to a 60 Hz mode on battery and later restores its prior mode while HDR is enabled
- **THEN** both emitted configurations keep `bt2100` color mode and the RGB range
