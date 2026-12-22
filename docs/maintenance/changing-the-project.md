# Changing the project

Use this recipe table to find the files, tests, docs, and behavior specs a change
touches. Every behavior change lands code, tests, docs, and OpenSpec specs together;
docs/tooling-only changes may set `skip_specs: true` in the change's
`.openspec.yaml`. See [`openspec.md`](openspec.md) and
[`documentation.md`](documentation.md).

## Change recipes

| Change | Files to touch | Tests | Docs | Spec delta? |
| --- | --- | --- | --- | --- |
| Policy config key/default/range | `power/tm2119_power/config.py`, `gnome-extension/xiaomi-power-osd@mhe10/prefs.js`, `docs/user/configuration.md`, `docs/user/usage.md` if behavior changes | `tests/test_config_policy.py`, `tests/test_ui_install.py`, `tests/test_docs.py` (config table/prefs keys) | `docs/user/configuration.md`, `docs/user/usage.md`, `docs/architecture/overview.md` if module behavior changes | Yes (`activity-power-policy`); installer-only keys also `power-policy-installation` |
| Optimizulina game set / shared detection settings | `power/optimizulina.py`, `power/tm2119_power/{activity,policy,daemon,status,daemon_runtime}.py`, `dmem-priority/*`, `install.sh`, `dmem-priority/{install,uninstall}.sh` | `tests/test_optimizulina.py`, `tests/test_activity.py`, `tests/test_daemon.py`, `tests/test_dmem_daemon.py`, `tests/test_dmem_component.py`, `tests/test_install.py`, `tests/test_docs.py` (status/config/docs needles) | `docs/architecture/optimizulina.md`, `docs/architecture/{overview,install-and-state}.md`, `docs/user/{usage,configuration,troubleshooting}.md`, `docs/operations/dmem-game-vram-priority.md`, `dmem-priority/README.md` | Yes (`optimizulina`, `activity-power-policy`, `power-policy-installation`) |
| Fullscreen sensor or fractional-scaling control | `gnome-extension/.../extension.js`, `power/tm2119_power/{fullscreen_sensor,display_layout,display_scaling,side_effects,daemon,daemon_runtime,migration,config}.py`, `scripts/install-power-osd.sh` | `tests/test_fullscreen_sensor.py`, `tests/test_display_scaling.py`, `tests/test_side_effects.py`, `tests/test_daemon.py`, `tests/test_migration.py`, `tests/test_ui_install.py`, `tests/test_docs.py` | `docs/architecture/optimizulina.md`, `docs/architecture/{overview,firmware-hotkey-ppd,install-and-state}.md`, `docs/user/{configuration,usage,troubleshooting}.md`, `docs/maintenance/{testing,rollout-and-rollback}.md` | Yes (`optimizulina`, `activity-power-policy`, `power-policy-installation`) |
| Policy/daemon behavior | `power/tm2119_power/{policy,daemon,daemon_runtime,adapters,state,status}.py`, `gnome-extension/.../prefs.js` if exposed | `tests/test_config_policy.py`, `tests/test_daemon.py`, `tests/test_daemon_runtime.py`, `tests/test_adapters.py`, `tests/test_cli.py` | `docs/user/usage.md`, `docs/architecture/overview.md`, `docs/architecture/firmware-hotkey-ppd.md` | Yes (`activity-power-policy`, `power-profile-sync` for Fn+K/EC sync) |
| D-Bus API, polkit, OSD, top-bar UI, or prefs UI | `power/tm2119_power/{dbus_api,cli,system}.py`, `gnome-extension/xiaomi-power-osd@mhe10/{extension.js,indicator.js,stylesheet.css,prefs.js,metadata.json,schemas/org.gnome.shell.extensions.xiaomi-power-osd.gschema.xml}`, `systemd/org.tm2119.PowerPolicy.conf`, `systemd/org.tm2119.power-policy.policy`, `systemd/50-tm2119-power-policy.rules.in`, `scripts/install-power-osd.sh` | `tests/test_dbus_api.py`, `tests/test_ui_install.py`, `tests/test_install.py` (extension staging), `tests/test_cli.py`, `tests/test_docs.py` | `docs/user/{configuration,usage,troubleshooting}.md`, `docs/architecture/overview.md`, `docs/maintenance/{repo-map,testing}.md` | Yes (`activity-power-policy` for daemon behavior; top-bar indicator/popup/placement/`GetUiVersion` in `power-policy-ui`; installation bridge/schema staging in `power-policy-installation`) |
| Managed side effect or restoration | `power/tm2119_power/{side_effects,daemon,migration,state}.py`, `install.sh`/`uninstall.sh` if restore ordering changes | `tests/test_side_effects.py`, `tests/test_daemon.py`, `tests/test_migration.py`, `tests/test_install.py` | `docs/user/usage.md`, `docs/user/troubleshooting.md`, `docs/architecture/install-and-state.md`, `docs/operations/laptop-state.md` if live state changes | Yes (`activity-power-policy`; uninstall/recovery also `power-policy-installation`) |
| Installed paths/files or installer flow | `install.sh`, `uninstall.sh`, `scripts/common.sh`, `scripts/install-power-osd.sh`, `systemd/*`, `modules-load/*`, `power/*`, `scripts/tm2119-*` | `tests/test_install.py`, `tests/test_ui_install.py`, `tests/test_acpi_provision.py`, `tests/test_docs_links.py`, `tests/test_docs.py` | `docs/user/installation.md`, `docs/architecture/{overview,install-and-state}.md`, `docs/maintenance/{repo-map,testing,rollout-and-rollback}.md`, `README.md` if component summary changes | Yes (`power-policy-installation`; extension schema staging/compilation and UI reload probing are also covered there) |
| RADV fix/provisioning/retirement | `scripts/tm2119-cu-fix.sh`, `scripts/provision-fixed-radv.sh`, `install.sh`, `uninstall.sh`, `systemd/tm2119-power-profile.service` | `tests/test_cu_fix.py`, `tests/test_provision_radv.py`, `tests/test_install.py` | `docs/architecture/radv-cu-fix.md`, `docs/user/installation.md`, `docs/user/troubleshooting.md`, `docs/maintenance/testing.md` (overrides) | Yes (`radv-cu-fix`; installer provisioning/retirement in `power-policy-installation`) |
| ACPI/DKMS provisioning or hotkey path | `acpi-call/*`, `acpi/tm2119-runtime.dsl`, `scripts/common.sh`, `scripts/tm2119-acpi-provision.sh`, `install.sh`, `uninstall.sh`, `systemd/tm2119-power-profile.service`, `modules-load/tm2119-power.conf`, `power/tm2119_power/{acpi_events,system,daemon}.py` | `tests/test_acpi_provision.py`, `tests/test_install.py`, `tests/test_acpi_events.py`, `tests/test_power_profile.py` | `docs/user/installation.md`, `docs/user/troubleshooting.md`, `docs/architecture/firmware-hotkey-ppd.md`, `docs/architecture/install-and-state.md` | Yes (`power-policy-installation` for provisioning/cleanup, `power-profile-sync` for hotkey) |
| Documentation or dev tooling only | `README.md`, `docs/**`, `CONTRIBUTING.md`, `AGENTS.md`, `dmem-priority/README.md`, `tools/**` | `tests/test_docs.py`, `tests/test_docs_links.py`, `tests/test_install.py` (doc scan), `tests/test_acpi_provision.py` (doc test) | The docs being changed; update `README.md` index and links | No behavior delta; use `skip_specs: true` only when no behavior/spec changes |
| `dmem-priority` component | `dmem-priority/*`, `docs/operations/dmem-game-vram-priority.md`, `docs/operations/laptop-state.md`, `tests/test_dmem_component.py` | `tests/test_dmem_component.py`, `tests/test_docs_links.py` | `dmem-priority/README.md`, `docs/operations/*`, `docs/maintenance/repo-map.md`, `docs/maintenance/rollout-and-rollback.md` | Only if runtime behavior covered by a spec changes; preserve the ownership boundary and component docs |

## Definition of done

1. **Tests pass:** `python3 -m unittest discover -s tests` is green. Add or update
   focused tests for the changed behavior; keep sandboxed tests deterministic and
   never touch the live system.
2. **Docs updated in the same change:** user-visible behavior, config keys/defaults,
   commands/status samples, installed paths, and troubleshooting stay accurate.
   Update `docs/user/configuration.md` for config changes, `docs/user/usage.md` for
   behavior/status changes, and `docs/architecture/install-and-state.md` for paths or
   state. Every new doc is linked from `README.md` and passes the reachability test.
3. **Specs stay truthful:** behavior changes include OpenSpec spec deltas under
   `openspec/changes/<change>/specs/...` (or modify existing specs by delta). Only
   pure docs/tooling changes without behavior changes may use `skip_specs: true`.
   Run `openspec validate --all --json`.
4. **Safety boundaries:** do not run `install.sh`/`uninstall.sh`, `dmem-priority`
   installers, `systemctl` mutations, cgroup changes, driver changes, or reboots
   during implementation/CI unless the task explicitly authorizes a live deployment.
   Live deployment is a separate, user-approved step; see
   [`rollout-and-rollback.md`](rollout-and-rollback.md).
5. **Rollout plan when runtime/install behavior changes:** name the deploy command,
   post-deploy checks, and rollback path in the change or its docs.
6. **Archive workflow:** after review and verification, archive the completed change
   with OpenSpec (`openspec archive` / the archive workflow); archived changes are
   history and are not rewritten. Never archive another active change.

## Guardrails for common mistakes

- **Do not move installed payload under `src/`** without updating `install.sh`,
  `uninstall.sh`, helper `ROOT` resolution, and all test fixtures. Keep payload paths
  stable unless the change explicitly owns that migration.
- **Do not edit doc-test needles to make a test pass** by weakening coverage; move
  the content to its new home and keep the assertion. Whitespace normalization is
  allowed; dropping behavior assertions is not.
- **Do not let root installers manage `dmem-priority`.** The component keeps its own
  scripts and docs; root `install.sh`/`uninstall.sh` remain power-control-only.
- **Keep both Optimizulina detector copies self-contained.** `dmem-priority/install.sh`
  copies `power/optimizulina.py` to `/usr/local/lib/dmem-priority/`; root `install.sh`
  installs its own copy under `/usr/local/lib/tm2119-power/`. Never make dmem import the
  power package or make root uninstall remove the dmem copy.
- **Preserve all display monitors on writes.** Refresh owns the built-in mode and
  fullscreen scaling owns its scale; both use `display_layout.py` to re-emit every
  logical monitor non-persistently and read the current layout before each write.
- **Do not run the `xwayland-native-scaling` trial or touch live display/gsettings**
  during implementation, tests, or docs work; it is a user-approved logout step.
- **Do not remove legacy recovery state** (backups, payload, manifests, recorded
  module paths, policy/conflict/runtime state) until restoration/retirement is
  verified complete; failures must preserve state for retry.
- **Do not reference out-of-repo history/archives** from project docs; keep all
  durable knowledge in the repository.
