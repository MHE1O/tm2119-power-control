# Rollout and rollback

This page is the safe-deployment checklist for the laptop. Implementation and CI
work must **not** run installers or change services; live rollout is a separate,
explicitly user-approved step.

## Hard safety rules

- Do **not** reboot, disable/stop/restart services, modify `/sys/fs/cgroup`, change
  drivers, or modify live system files without the user's explicit consent.
- Do **not** run `./install.sh`, `./uninstall.sh`, or `dmem-priority/{install,uninstall}.sh`
  during documentation, test, or review work, and do not run them from an isolated
  worktree against the live system.
- Preserve `/etc/tm2119-power/policy.conf`, `/var/lib/tm2119-power/*` recovery state,
  and the `dmem-priority` deployment unless a verified restore/rollback says
  otherwise. On any restoration failure, preserve state for retry.
- The root power-control installers never manage `dmem-priority`; `dmem-priority`
  scripts never touch power-control files. Keep that boundary during rollout and
  rollback.
- Never touch or link the out-of-repo history/archive from project docs or scripts.

## Preflight (read-only)

From the clean main checkout (not a temporary feature worktree):

```sh
git status --short                 # clean expected
python3 -m unittest discover -s tests
openspec validate --all --json
```

Record the live baseline read-only before any deployment:

```sh
sha256sum /usr/local/sbin/dmem-priority /etc/systemd/system/dmem-priority.service /etc/dmem-priority.conf
for s in tm2119-power-profile.service power-profiles-daemon.service dmem-priority.service; do
  printf '%s enabled=%s active=%s\n' "$s" "$(systemctl is-enabled "$s" 2>&1)" "$(systemctl is-active "$s" 2>&1)";
done
powerprofilesctl get
busctl --system status org.tm2119.PowerPolicy
tm2119-cu-fix check
```

Compare with [`../operations/laptop-state.md`](../operations/laptop-state.md) and the
deployed dmem hashes in [`../../dmem-priority/README.md`](../../dmem-priority/README.md).
Any unexpected difference is a reason to stop and inspect before deploying.

## Power-control deploy

1. Land/merge the reviewed change on `main`; run the full suite and
   `openspec validate --all --json` there.
2. From a logged-in GNOME desktop session on the laptop, in the main checkout:

   ```sh
   ./install.sh
   ```

   The installer requests sudo, updates dependencies (including
   `glib-compile-schemas`), rebuilds/installs the patched PPD binary, provisions fixed
   distribution RADV packages when needed, installs ACPI sources/DKMS registration,
   installs the shared `optimizulina.py` copy, migrates conflicts, stages and
   schema-compiles the extension in a temporary sibling, swaps in the top-bar
   UI/OSD extension (including `indicator.js`, `prefs.js`, `GetFocusedWindowState`,
   and `GetUiVersion`), and restarts `tm2119-power-profile.service`. Extension
   staging/schema-compile failure preserves the previous extension and does not block
   the policy-service restart. Re-running is idempotent and preserves `policy.conf`,
   recorded conflict originals, and desktop-user placement settings in dconf.

   The same approved `./install.sh` also deploys the pending HDR-preservation fix
   from `power/tm2119_power/display_layout.py` (merged in the repo before this UI
   change, but still pre-fix on the live laptop until this install). Do not split the
   deployment: this single install is the approved step that replaces the pre-fix
   display helper before fullscreen scaling is re-verified.
3. Verify (read-only):

   ```sh
   systemctl is-enabled tm2119-power-profile.service power-profiles-daemon.service
   systemctl is-active  tm2119-power-profile.service power-profiles-daemon.service
   journalctl -u tm2119-power-profile.service -b --no-pager
   busctl --system status org.tm2119.PowerPolicy
   powerprofilesctl get
   sudo tm2119-power-profile status
   tm2119-cu-fix check
   ```

   `status` should show the new `Optimizulina` and `Fullscreen scaling` lines when the
   new version is running. For the top-bar UI, confirm
   `gnome-extensions info xiaomi-power-osd@mhe10` is `ACTIVE`, check
   `gdbus call --session --dest org.gnome.Shell --object-path /org/tm2119/PowerProfile --method org.tm2119.PowerProfile.GetUiVersion`
   returns `('2',)`, and confirm the panel button/compact popup appear and that
   **All settings → Appearance** shows the persisted panel box/position. If the
   installer warned that `GetUiVersion` is stale/missing or
   `GetFocusedWindowState` is not loaded, log out and back in before judging the UI.
   Reinstalling must not reset the desktop user's panel placement. For the deployed
   HDR fix, verify a qualifying fullscreen game with `game_disable_fractional_scaling`
   keeps `color-mode` (`bt2100`) and `rgb-range` (`auto`) across scale-1 apply and
   restore; close the game afterward. Live validation of scale-1/restore and the
   `xwayland-native-scaling` trial remain separate user-approved checks (see
   [`../user/troubleshooting.md`](../user/troubleshooting.md#fullscreen-scaling-and-native-scaling-trial)).
   After the deploy and observation, update the pending HDR/UI notes in
   [`../operations/laptop-state.md`](../operations/laptop-state.md); they remain
   pending until this actual deployment occurs.

4. Confirm `dmem-priority` was not touched: service state and hashes still match the
   preflight baseline. The live state snapshot description in
   [`../operations/laptop-state.md`](../operations/laptop-state.md) may be updated in a
   docs-only follow-up after observation.

## Power-control rollback

- **Revert and reinstall:** revert the offending commit(s) on `main`, then run
  `./install.sh` from the main checkout. Policy config and original conflict state are
  preserved, so reinstall restores the previous behavior without losing user settings.
  For a top-bar UI regression, the staged extension installer recompiles the schema
  and swaps the reverted extension files; existing desktop-user placement keys in
  dconf are left intact, and a logout/login is required if the running Shell cached
  old modules/schema metadata. The installer removes its staging backup after a
  successful swap; if the immediate culprit is only the extension UI, either reinstall
  from the reverted checkout or remove the extension directory with the normal
  uninstall flow and log out/in. If extension install fails mid-deploy, the previous
  extension directory is preserved and `install.sh` still restarts the policy service.
- **Full uninstall:** run `./uninstall.sh` from the main checkout. It restores recorded
  falcond/auto-power-profile/GSD/`amdgpu_dpm` states and managed side effects even when
  the service is already stopped (including saved fullscreen scaling from
  `runtime-state.json`); removes the utility's DKMS registration, helpers,
  policy/config/state, D-Bus/polkit/prefs integration, and OSD extension; and leaves
  fixed distribution RADV drivers installed and untouched. On any restoration or
  cleanup failure it exits non-zero and preserves recovery state for retry; fix the
  reported problem and re-run.
- **State:** `/var/lib/tm2119-power/conflict-state.json` and `runtime-state.json` hold
  originals; `/etc/tm2119-power/policy.conf` holds user policy. Preserve them during
  failure; they are removed only after successful restoration/uninstall.
- **RADV:** fixed distribution packages are never uninstalled by the uninstaller;
  legacy custom-patched drivers are rolled back only when hash verification proves it.
  See [`../architecture/radv-cu-fix.md`](../architecture/radv-cu-fix.md).
- **Docs-only changes** (such as `organize-project-structure`) need only a git revert;
  they do not change live state.

## dmem-priority deploy/rollback (separate, explicit consent)

The in-repo `dmem-priority/` component is deployed only by its own scripts and only
after the user explicitly approves live changes. The full design, detection, tests,
state, and manual rollback are in
[`../operations/dmem-game-vram-priority.md`](../operations/dmem-game-vram-priority.md);
the component overview/hashes are in
[`../../dmem-priority/README.md`](../../dmem-priority/README.md).

- **Deploy:** `sudo ./dmem-priority/install.sh` preserves an existing
  `/etc/dmem-priority.conf`, installs the daemon plus its self-contained
  `/usr/local/lib/dmem-priority/optimizulina.py` detector copy and unit with fixed
  modes, runs
  `systemctl daemon-reload`, enables/restarts `dmem-priority.service`, and prints the
  reboot caveat. Then confirm `systemctl is-enabled dmem-priority` and
  `systemctl is-active dmem-priority`, and compare `sha256sum` of the installed daemon,
  unit, config, and detector copy against `dmem-priority/README.md` (and the deployed
  power copy at `/usr/local/lib/tm2119-power/optimizulina.py` against the repo source).
- **Rollback:** `sudo ./dmem-priority/uninstall.sh` disables/stops the service,
  removes the artifacts including `/usr/local/lib/dmem-priority/optimizulina.py`, and
  reloads systemd. The manual fallback is in
  [`../operations/dmem-game-vram-priority.md`](../operations/dmem-game-vram-priority.md);
  do not manually remove files unless the component script cannot run and the user
  approves.
- **Reboot caveat:** a full `dmem` reset (controller chain state and VRAM charged to
  root before `dmem` was enabled) requires a reboot; the service re-enables the chain
  at boot. Do not reboot, disable, or restart the service without user consent.
- **Snapshot rule:** the repo copy is the maintained source; redeploying it to live is
  a separate approved action. The live deployment's dated state/hashes are recorded in
  [`../operations/laptop-state.md`](../operations/laptop-state.md).

## Post-change hygiene

After merge and successful deployment, optionally clean the local `.build` stale Mesa
trees and merged feature branches as described in
[`build-and-cleanup.md`](build-and-cleanup.md). Cache/branch cleanup is local and
git-only; it must not touch live files or services.
