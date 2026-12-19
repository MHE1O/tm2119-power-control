# Troubleshooting

Start with the service journal and status output:

```sh
systemctl status tm2119-power-profile.service
journalctl -u tm2119-power-profile.service -b
tm2119-power-profile status
```

For installation and update steps, see [`installation.md`](installation.md).
For installed paths and state files, see
[`../architecture/install-and-state.md`](../architecture/install-and-state.md).

## ACPI / `acpi_call`

`tm2119-power-profile.service` runs `/usr/local/bin/tm2119-acpi-provision` before
the RADV check and the daemon. It accepts an existing `/proc/acpi/call` or a
successful `modprobe acpi_call`, otherwise builds only `tm2119_acpi_call/1.2.2` for
the running kernel (`dkms build -m tm2119_acpi_call -v 1.2.2 -k $(uname -r)`) or
compiles `/usr/src/tm2119_acpi_call-1.2.2/` directly against
`/lib/modules/$(uname -r)/build` into
`/run/tm2119-power/acpi-call/$(uname -r)`. It never invokes a package manager.

- **Missing headers:** the journal names `/lib/modules/$(uname -r)/build`. Install
  matching kernel headers and the distribution's kernel-header meta-package, then
  run `sudo /usr/local/bin/tm2119-acpi-provision` or restart the service.
- **Secure Boot / MOK rejection:** the journal reports a signature/MOK failure
  (distinct from missing headers) and prints
  `sudo mokutil --import /var/lib/dkms/mok.pub`. Enroll the key with `mokutil` during
  the next reboot; the service retries loading automatically after enrollment.
- **Missing module:** run `sudo /usr/local/bin/tm2119-acpi-provision` and inspect the
  journal. Kernel updates normally rebuild the module through DKMS without a manual
  build or `./install.sh` rerun.
- **Repeated hotkey warnings:** an Fn+K event without an STNM change within the 2 s
  window is ignored by design; see
  [`../architecture/firmware-hotkey-ppd.md`](../architecture/firmware-hotkey-ppd.md).

## RADV driver provisioning

`tm2119-cu-fix check` reports per-path health; `tm2119-cu-fix fix` fails loudly if an
installed path is unfixed/unverified or its legacy payload is missing;
`tm2119-cu-fix restore` only rolls back hash-verified legacy drivers; and
`tm2119-cu-fix retire-legacy` removes legacy artifacts only after every installed
path is verified upstream-fixed.

- **Unfixed or unknown driver after a Mesa update:** re-run `./install.sh`. The
  installer sandbox-verifies fixed distribution candidates for every installed
  architecture and fails with guidance when none is available; it does not build
  Mesa from source.
- **Service refuses to start with an unfixed driver:** check the journal for the
  unhealthy path reported by `tm2119-cu-fix fix`, then re-run `./install.sh`.
- **Legacy payload or backup cleanup failed:** the recovery state is preserved for
  retry; fix the filesystem/permission problem and re-run `./install.sh` or
  `tm2119-cu-fix retire-legacy`. Details are in
  [`../architecture/radv-cu-fix.md`](../architecture/radv-cu-fix.md).

## PPD, holds, and policy state

- **`PPD unavailable` / `refresh failed` warnings:** PPD may be restarting or absent.
  The daemon logs the failure, keeps the last known state, and reconciles when PPD
  returns; if it persists, check `systemctl status power-profiles-daemon.service`.
- **External PPD holds:** holds owned by another program are respected; the daemon
  defers base-profile writes while external holds exist and reconciles when they
  release. See [`usage.md`](usage.md#ppd-holds-and-external-programs).
- **Status says `unavailable (service not running)`:** the service has not started or
  has not written `/run/tm2119-power/state.json`; check the journal and service state.
- **Manual selection not persisted after unplug/reboot:** with default
  `remember_user_profile = false`, manual selections are temporary; set
  `remember_user_profile = true` to persist the configured AC/battery profile.
- **A policy change was rejected:** values are validated before persistence; check the
  range/type in [`configuration.md`](configuration.md). The active policy remains
  unchanged on invalid input.

## Side effects and OSD

- **Side effects show `pending`:** a side-effect operation failed and will be retried;
  the journal contains the failure (for example desktop not ready for `gdctl`, a
  missing USB device, or a `systemctl` timeout). Originals stay in
  `/var/lib/tm2119-power/runtime-state.json` until restoration succeeds.
- **No OSD or warning:** verify the `xiaomi-power-osd@mhe10` extension is installed and
  enabled for the desktop user. If the running Shell could not enable a newly copied
  extension, installation warns that a logout/login is needed. Profile switching
  continues without the OSD; a missing `ShowWarning` is logged. There is no desktop
  notification fallback.
- **Display refresh or brightness changed unexpectedly:** the refresh 60 Hz and
  brightness-cap side effects are opt-in and default off. Check the relevant
  `*_enabled` setting and the journal; on AC/disable/stop/uninstall the daemon restores
  the saved prior state.

## Conflict and uninstall failures

If `uninstall.sh` reports a restoration or cleanup failure, it exits non-zero and
preserves the saved state, policy config, recorded module paths, bundled source,
helpers, and RADV recovery state for retry. Fix the reported problem and re-run
`./uninstall.sh`; the cleanup is idempotent and tolerates already-absent items.
Details are in
[`../architecture/install-and-state.md`](../architecture/install-and-state.md) and
[`../maintenance/rollout-and-rollback.md`](../maintenance/rollout-and-rollback.md).

## Logs and health checks

```sh
systemctl status tm2119-power-profile.service power-profiles-daemon.service
journalctl -u tm2119-power-profile.service -b --no-pager
tm2119-power-profile status
powerprofilesctl get
tm2119-cu-fix check
```

`tm2119-power-profile status` prints GNOME ActiveProfile, EC STNM, DPTC, CPU EPP, and
the policy snapshot; see [`usage.md`](usage.md#status-output).
