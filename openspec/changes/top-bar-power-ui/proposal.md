# Proposal

## Why

TM2119 policy settings are currently reachable only through the GNOME extension preferences window or the CLI. The extension has no top-bar entry point, so checking the active profile or changing the main daily switches requires opening a separate preferences app. The extension also lacks configurable top-bar placement.

## What Changes

- Extend the existing `xiaomi-power-osd@mhe10` extension with a top-bar panel button showing the current effective power profile icon.
- Add a compact xray-style popup menu containing:
  - a live status header with a detailed status submenu;
  - Power Saver / Balanced / Performance profile pills using `SelectProfile`;
  - switches for `automatic_policy` and `game_disable_fractional_scaling` using `SetPolicy`;
  - Refresh and All settings actions.
- Keep all policy mutations on the existing system D-Bus `org.tm2119.PowerPolicy` API and desktop-user polkit rule; no new privileged helper or additional sudo prompt.
- Add an extension-local GSettings schema for top-bar placement (`panel-box`: left/center/right, `panel-position`: index) and edit it in the existing preferences window.
- Add a session D-Bus `GetUiVersion` probe so installation can warn when the running GNOME Shell is still using cached old extension code.
- Install the extension via a staging swap: compile the schema before replacing the previous extension, preserve the previous extension on failure, and do not prevent the policy service restart when extension installation fails.
- Keep existing OSD/sensor D-Bus behavior available even if top-bar UI or settings initialization fails.
- Keep the existing `game_disable_fractional_scaling` behavior and HDR preservation contract unchanged; deploying the updated extension also deploys the already-fixed display layout helper.

## Capabilities

### New Capabilities

- `power-policy-ui`: Top-bar power indicator, popup controls, status display, placement settings, and UI capability probe for the TM2119 extension.

### Modified Capabilities

- `power-policy-installation`: The extension installer installs and compiles the extension settings schema, stages the extension swap safely, advertises UI version for reload detection, and keeps the extension enabled.

## Out of Scope

- No new pkexec helper or alternate authorization path for policy changes.
- No low-battery or 60 Hz refresh switches in the popup; those remain in the full settings window.
- No drag-and-drop top-bar placement, icon-size, tooltip, or top-bar text settings.
- No new display-scaling mode or change to HDR/color-mode handling.
- No changes to the OSD, focused-window sensor, or daemon policy behavior.
