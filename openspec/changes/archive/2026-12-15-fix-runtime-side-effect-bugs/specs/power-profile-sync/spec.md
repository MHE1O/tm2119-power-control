# Spec Delta

## ADDED Requirements

### Requirement: Fn+K wait expires despite EC read errors

A started Fn+K wait SHALL expire at its bounded deadline even when EC STNM reads raise errors. When the deadline passes, the daemon SHALL clear the pending wait, stop the hotkey poll timer, and resume EC-only polling.

#### Scenario: STNM polling raises until after the deadline

- **WHEN** a hotkey wait is active and `get_stnm()` raises repeatedly past the wait deadline
- **THEN** the daemon clears the pending wait at the deadline, stops retrying for that hotkey event, and resumes EC polling
