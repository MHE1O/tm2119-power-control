# Firmware, hotkey, and PPD synchronization

This page explains how the TM2119 hardware profile path, the ACPI hotkey, GNOME,
and `power-profiles-daemon` (PPD) stay synchronized. Operator-visible rules are in
[`../user/usage.md`](../user/usage.md).

## Xiaomi firmware path

The runtime SSDT (`acpi/tm2119-runtime.dsl`, compiled to `tm2119-runtime.aml`)
exposes a narrow wrapper around the firmware's **HAC1** AC profile table. `\APPL`
selects the EC `STNM` mode (Eco `0x02`, Balanced `0x01`, Turbo `0x03`) and submits
the correctly padded `SVRF` / ALIB `0x0C` payload. After every transition the
service verifies **`\DPTC=0`**, preventing the broken dynamic thermal-query path
from reaching the malformed `SVRP` buffer and its associated errors or unsafe
thermal limit.

The profile power limits and CPU EPP values are listed in
[`overview.md`](overview.md#firmware-profile-mapping). Only
`tm2119-power-profile.service` writes the HAC1/EC path automatically; the CLI
`apply` command remains an explicit root maintenance escape hatch outside automatic
policy. While the daemon runs, an `apply`-driven EC change is observed by STNM
polling and treated as a manual selection.

## Event-driven synchronization

The daemon runs a GLib main loop with Python D-Bus bindings. It does **not** run a
`gdbus`/ACPI 0.5 s idle loop; the only periodic fallback is the configurable 2 s EC
STNM poll.

- Subscribes to PPD `PropertiesChanged` (`ActiveProfile`, `ActiveProfileHolds`,
  `ActionsInfo`) and PPD `NameOwnerChanged` for restart reconciliation.
- Enumerates UPower devices once and subscribes to the line-power `Online` property
  and `DisplayDevice` battery percentage/state changes.
- Watches the ACPI generic-netlink group for Xiaomi WMI event `0x16`. Hotkey handling
  polls EC STNM at 50 ms for a bounded 2 s window after EVFN and ignores spurious
  events without an STNM change.
- Keeps a 2 s (configurable via `ec_poll_interval_seconds`) EC STNM fallback poll for
  EC-only changes; unchanged state produces no profile application or OSD.
- Runs a bounded fullscreen-sensor poll (0.5–1 s target, ≤ 1 s timeout, no overlap,
  isolated from the main loop) **only while an Optimizulina game is active** and
  automatic policy is on, regardless of the fullscreen-scaling switch, so
  `optimizulina.fullscreen` stays accurate. `gdctl show -p` is cached around display
  transitions instead of running on every poll; idle paths spawn no helper. A hung
  sensor does not block PPD/UPower policy handling. See
  [`optimizulina.md`](optimizulina.md#fullscreen-sensor).
- Coalesces all PPD/UPower event notifications through a single GLib idle
  reconciliation, suppressing duplicate self-originated notifications.
- Installs `SIGTERM`/`SIGINT` handlers that release PPD holds and inhibitions and
  restore managed side effects (including fullscreen scaling) before exit.
- If D-Bus/GLib or a listener is unavailable, logs the failure and falls back to a
  low-frequency poll so the service still starts and applies policy.

`acpi_events.py` implements the minimal generic-netlink listener. If generic netlink
is unavailable, the service warns and continues using EC polling. The first
successful EC read recovers startup state; repeated EC read errors during a hotkey
wait do not extend the bounded wait past its deadline.

## Hotkey and GNOME synchronization

The root Python service joins the ACPI generic-netlink multicast group and accepts
Xiaomi WMI notification `0x16`. It reads `\_SB.PCI0.WMID.EVFN`, then polls EC STNM at
50 ms for a bounded 2 s window until it actually changes (since `_Q24`'s HPTC path
updates STNM after a ~500 ms firmware delay) before recording the manual selection,
applying the safe HAC1 route, updating GNOME/PPD, and showing one OSD. An Fn+K event
with no STNM change is ignored rather than re-announcing the current profile.

GNOME ActiveProfile changes take the reverse path: the daemon applies the matching
hardware profile, updates PPD/manual state as needed, and shows the OSD. EC-only
changes (for example a profile changed from firmware or the CLI) are detected by the
2 s fallback poll and treated as manual selections. Unchanged state does not
reapply hardware or re-announce OSD messages.

Manual-selection persistence, precedence, and hold handling are described in
[`../user/usage.md`](../user/usage.md#automatic-policy-and-manual-selections).

## PPD compatibility

The included patch (`patches/power-profiles-daemon-tm2119.patch`) is against PPD
commit `1a151ccd8bb42c050960f65ca3dee31effde6b36`. It skips per-policy boost writes
because this firmware rejects both the global and per-policy boost switches, and it
disables the generic `platform_profile` driver on this model; boost and the firmware
profile are owned by the EC/HAC1 path instead. It must remain applied with those
restrictions.

PPD 0.30 exposes a read/write `ActiveProfile` D-Bus property (no `SetActiveProfile`
method), `HoldProfile`/`ReleaseProfile`, and the patched `SetActionEnabled` method
used for `amdgpu_dpm`. The daemon writes `ActiveProfile` via
`org.freedesktop.DBus.Properties.Set` and models PPD's no-op when the requested
profile equals the effective profile.

- AC-only Optimizulina game and performance-app overrides use
  `HoldProfile("performance", ..., "tm2119-power-profile")`; power-saver wins when
  multiple holds exist, and releasing the last hold restores PPD's selected base.
- The daemon identifies its own holds by `ApplicationId` because PPD does not expose
  hold cookies in `ActiveProfileHolds`; it tracks the returned cookie for release.
- External holds from other programs are respected: their `ActiveProfile` changes are
  applied and announced once without becoming a manual base selection; an external
  `power-saver` hold takes precedence over a game/performance-app `performance` hold;
  base-profile writes are deferred while external holds exist.
- When an external hold releases, PPD may briefly restore a stale selected base; the
  daemon coalesces the signal through one idle reconciliation and applies the pending
  base/activity profile directly, without applying hardware or OSD for the transient
  profile.
- Hold release is verified before clearing tracking: a failed `ReleaseProfile` keeps
  the tracked state for retry rather than pretending the hold is gone.
- If PPD disappears, the daemon marks it unavailable, waits for restart, and
  reconciles subscriptions and state when the name owner returns. After PPD restarts,
  the daemon reasserts configured side effects and PPD actions.

The PPD action state (`amdgpu_dpm`) is persisted through the patched action toggle and
PPD's `/var/lib/power-profiles-daemon/state.ini`; the recorded original state lives in
`/var/lib/tm2119-power/conflict-state.json`. See
[`../user/usage.md`](../user/usage.md#managed-side-effect-power-settings) for the
operator behavior.
