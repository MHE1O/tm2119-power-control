# power-profile-sync Specification

## Purpose

Defines the Fn+K hotkey synchronization contract between the firmware, the daemon, and GNOME: a hotkey press is applied and announced only for the firmware's new profile value, and an event with no firmware change is ignored rather than re-announced.

## Requirements

### Requirement: Fn+K applies and announces the firmware's new profile

When a Fn+K WMI event arrives, the daemon SHALL apply and announce the profile corresponding to the firmware STNM value *after* it changes, not the value read before the firmware transition completes.

#### Scenario: firmware updates STNM after a delay

- **WHEN** Fn+K is pressed on Eco and the firmware STNM changes to Balanced only after a delay longer than the daemon's initial wait
- **THEN** the daemon applies Balanced, sets GNOME to Balanced, and shows the Balanced OSD exactly once

#### Scenario: firmware updates STNM promptly

- **WHEN** Fn+K is pressed and STNM changes to the next profile within the daemon's wait window
- **THEN** the daemon applies and announces that next profile exactly once

### Requirement: hotkey event without STNM change produces no OSD or re-application

If STNM does not differ from the current profile within the bounded wait after a hotkey event, the daemon SHALL NOT re-apply the current profile and SHALL NOT show an OSD for it.

#### Scenario: spurious or premature event

- **WHEN** a WMI event arrives but STNM still equals the current profile when the wait expires
- **THEN** the current profile is left untouched and no OSD is shown

### Requirement: EC-only changes are still detected by polling

The daemon SHALL continue to detect firmware profile changes that arrive without a handled WMI event via its polling path, applying and announcing the new profile.

#### Scenario: change noticed by polling

- **WHEN** STNM differs from the last known profile while GNOME is unchanged, with no hotkey event handled in that cycle
- **THEN** the daemon sets GNOME to the STNM profile, reapplies it, and shows its OSD

### Requirement: Fn+K wait expires despite EC read errors

A started Fn+K wait SHALL expire at its bounded deadline even when EC STNM reads raise errors. When the deadline passes, the daemon SHALL clear the pending wait, stop the hotkey poll timer, and resume EC-only polling.

#### Scenario: STNM polling raises until after the deadline

- **WHEN** a hotkey wait is active and `get_stnm()` raises repeatedly past the wait deadline
- **THEN** the daemon clears the pending wait at the deadline, stops retrying for that hotkey event, and resumes EC polling
