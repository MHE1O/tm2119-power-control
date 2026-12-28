# Repository map

Every top-level item and directory zone: purpose, whether it is installed, and who
owns it. Installed path details and state files are in
[`../architecture/install-and-state.md`](../architecture/install-and-state.md); tests
and overrides are in [`testing.md`](testing.md).

## Zones

| Zone | Items | Installed? | Owner |
| --- | --- | --- | --- |
| Installed payload (kept at the repo root) | `power/`, `scripts/`, `systemd/`, `acpi/`, `acpi-call/`, `gnome-extension/`, `modules-load/`, `patches/` | Yes (selected files, by `install.sh`) | Power-control installer / daemon |
| Separate component | `dmem-priority/` | Only via its own `dmem-priority/install.sh` | Separate optional installer; never root `install.sh`/`uninstall.sh` |
| Developer tools | `tools/` | No | Maintainers |
| Documentation | `README.md`, `CONTRIBUTING.md`, `AGENTS.md`, `docs/` | No | Maintainers |
| Behavior specs and change history | `openspec/` | No | Maintainers / OpenSpec workflow |
| Tests | `tests/` | No | Maintainers / CI |
| Local build cache (ignored) | `.build/`, `__pycache__/` | No (generated locally) | Build/test runs |
| Legal | `LICENSE` | No | Project (GPL-3.0-or-later; bundled `acpi_call` retains its own notice) |

## Top-level files

| Path | Purpose | Installed? | Owner |
| --- | --- | --- | --- |
| `README.md` | Short landing page: what it is, components, quick install/use/uninstall, docs index, model warning | No | Maintainers |
| `CONTRIBUTING.md` | Maintainer quick start and definition of done, linking into `docs/maintenance/` | No | Maintainers |
| `AGENTS.md` | Short agent guide: live dmem safety constraints, repo map pointer, test/validate commands, doc/OpenSpec rules | No | Maintainers |
| `LICENSE` | GPL-3.0-or-later license text; linked from `README.md` | No | Project |
| `.gitignore` | Ignores `.build/`, `__pycache__/`, `*.py[cod]` | No | Maintainers |
| `install.sh` | Root installer: self-execs under `sudo`, installs deps/PPD/AML/helpers/DKMS/OSD, migrates conflicts, starts the service | Not installed (run from repo) | Power-control installer |
| `uninstall.sh` | Root uninstaller: restores conflicts/side effects, removes integration, preserves recovery state on failure | Not installed (run from repo) | Power-control installer |

## Payload directories

| Path | Purpose | Installed path / note |
| --- | --- | --- |
| `acpi/tm2119-runtime.dsl` | Runtime SSDT source wrapping the firmware HAC1/EC path | Compiled via `iasl` into `.build/tm2119-runtime.aml`, then installed to `/usr/local/share/tm2119/tm2119-runtime.aml` |
| `acpi-call/` | Bundled `acpi_call` kernel module source: `acpi_call.c`, `Makefile`, `dkms.conf` | Copied to `/usr/src/tm2119_acpi_call-1.2.2/`; DKMS registration `tm2119_acpi_call/1.2.2` rebuilds per kernel |
| `acpi-call/acpi_call.c` | Original `acpi_call` kernel module source; retains its own copyright/license | See `acpi-call/acpi_call.c` and `LICENSE` |
| `gnome-extension/xiaomi-power-osd@mhe10/` | GNOME Shell extension: `extension.js` (`ShowProfile`, `ShowWarning`, `GetFocusedWindowState`, `GetUiVersion`), top-bar `indicator.js` and scoped `stylesheet.css`, `metadata.json` (`settings-schema`), `schemas/org.gnome.shell.extensions.xiaomi-power-osd.gschema.xml` (placement settings), `prefs.js` full settings UI plus Appearance placement controls | Staged and schema-compiled by `scripts/install-power-osd.sh`, then copied to `~/.local/share/gnome-shell/extensions/xiaomi-power-osd@mhe10/` for the desktop user |
| `modules-load/tm2119-power.conf` | Boot-time module list (`acpi_call`, `acpi_configfs`) | `/etc/modules-load.d/tm2119-power.conf` |
| `patches/power-profiles-daemon-tm2119.patch` | TM2119 PPD restrictions and `SetActionEnabled` support | Applied to the pinned PPD source under `.build/power-profiles-daemon`; built binary goes to `/usr/local/libexec/power-profiles-daemon-tm2119` |
| `power/tm2119_power/` | Daemon, policy engine, adapters, CLI, migration, state, status, side effects | `/usr/local/lib/tm2119-power/tm2119_power/`; entry points `/usr/local/bin/tm2119-power-profile` and the service unit |
| `power/optimizulina.py` | Canonical shared Optimizulina game detector, PID/UID helpers, shared detection settings/reload | `/usr/local/lib/tm2119-power/optimizulina.py` for power; self-contained copy `/usr/local/lib/dmem-priority/optimizulina.py` for dmem |
| `scripts/common.sh` | Shared distro, desktop-user, package ownership/build-identity/integrity, DKMS, and `acpi_call` provider helpers (sourced); runtime dependencies include `glib2` (pacman/dnf) or `libglib2.0-bin` (apt) for `glib-compile-schemas` | `/usr/local/lib/tm2119-power/common.sh` for the installed `tm2119-cu-fix` helper |
| `scripts/build-install-power-profiles-daemon.sh` | Clones/builds pinned PPD and installs the patched binary | Not installed; produces `/usr/local/libexec/power-profiles-daemon-tm2119` |
| `scripts/provision-fixed-radv.sh` | Detects, sandbox-verifies, provisions fixed distribution RADV packages, and records per-path hashes | Not installed; run from the repo by `install.sh` |
| `scripts/tm2119-cu-fix.sh` | Per-path `check`/`fix`/`restore`/`retire-legacy` helper with package-sibling verification and atomic manifest refresh | `/usr/local/bin/tm2119-cu-fix` (sources installed `common.sh`) |
| `scripts/tm2119-acpi-provision.sh` | Scoped service-start `acpi_call` recovery helper | `/usr/local/bin/tm2119-acpi-provision` |
| `scripts/tm2119-power-profile` | CLI wrapper setting `PYTHONPATH`/`TM2119_AML` and invoking `python3 -m tm2119_power` | `/usr/local/bin/tm2119-power-profile` |
| `scripts/install-power-osd.sh` | Stages the extension in a temporary sibling, compiles its GSettings schema, swaps on success while preserving the previous extension on failure, enables it, and probes `GetFocusedWindowState`/`GetUiVersion` for logout/login warnings | Not installed; run from the repo during install (failure is non-fatal in `install.sh`) |
| `systemd/tm2119-power-profile.service` | Root policy service unit with strict ACPI and non-fatal (`-`) RADV `ExecStartPre` helpers | `/etc/systemd/system/tm2119-power-profile.service` |
| `systemd/power-profiles-daemon.tm2119.conf` | PPD service drop-in | `/etc/systemd/system/power-profiles-daemon.service.d/90-tm2119-boost.conf` |
| `systemd/org.tm2119.PowerPolicy.conf` | System D-Bus policy for `org.tm2119.PowerPolicy` | `/etc/dbus-1/system.d/org.tm2119.PowerPolicy.conf` |
| `systemd/org.tm2119.power-policy.policy` | Polkit action `org.tm2119.power-policy.modify` | `/usr/share/polkit-1/actions/org.tm2119.power-policy.policy` |
| `systemd/50-tm2119-power-policy.rules.in` | Polkit rule template scoped to the desktop user | `/etc/polkit-1/rules.d/50-tm2119-power-policy.rules` (`@DESKTOP_USER@` substituted) |

## Component, tools, docs, tests, and OpenSpec

| Path | Purpose | Installed? |
| --- | --- | --- |
| `dmem-priority/README.md` | Component overview, live snapshot and maintained-repo hashes, shared detector dependency, ownership boundary, optional install/uninstall usage | No |
| `dmem-priority/dmem-priority` | Maintained daemon using the shared Optimizulina detector copy (live snapshot unchanged until redeploy) | Only via `dmem-priority/install.sh` |
| `dmem-priority/dmem-priority.service` | Byte-for-byte snapshot of `/etc/systemd/system/dmem-priority.service` | Only via `dmem-priority/install.sh` |
| `dmem-priority/dmem-priority.conf` | Byte-for-byte snapshot of `/etc/dmem-priority.conf` | Only via `dmem-priority/install.sh` if absent |
| `dmem-priority/install.sh`, `uninstall.sh` | Optional separate component scripts (never invoked by root installers) | No |
| `tools/measure-power.sh` | Dev-only idle power measurement helper | No |
| `tools/README.md` | Measurement usage, methodology, output fields, dev-only note | No |
| `docs/user/` | Operator docs: `installation.md`, `configuration.md`, `usage.md`, `troubleshooting.md` | No |
| `docs/architecture/` | Internals: `overview.md`, `optimizulina.md`, `firmware-hotkey-ppd.md`, `radv-cu-fix.md`, `install-and-state.md` | No |
| `docs/maintenance/` | Maintainer guides: `repo-map.md`, `testing.md`, `changing-the-project.md`, `documentation.md`, `openspec.md`, `build-and-cleanup.md`, `rollout-and-rollback.md` | No |
| `docs/operations/` | Live-system records: `laptop-state.md`, `dmem-game-vram-priority.md` | No |
| `tests/` | Unit and sandboxed integration tests (`test_*.py`, `fixtures/`) | No |
| `openspec/config.yaml` | OpenSpec schema configuration (unchanged) | No |
| `openspec/specs/` | Durable behavior specs (`activity-power-policy`, `optimizulina`, `power-policy-installation`, `power-policy-ui`, `power-profile-sync`, `radv-cu-fix`) | No |
| `openspec/changes/` | Active changes and `archive/` history; archived changes are immutable | No |
| `.build/` (gitignored, generated locally) | PPD source clone/build and generated `tm2119-runtime.aml`; historical stale Mesa trees may remain until cleaned (see [`build-and-cleanup.md`](build-and-cleanup.md)) | No (generated) |

## Details that matter

- **Payload stays at the root.** `install.sh`, `uninstall.sh`, helper `ROOT`
  resolution, and many tests depend on `power/`, `scripts/`, `systemd/`, `acpi/`,
  `acpi-call/`, `gnome-extension/`, `modules-load/`, and `patches/` staying at the
  repository root. Do not move them under `src/` without updating all of those.
- **`tools/` is dev-only.** Nothing under `tools/` is copied or referenced by
  `install.sh` or `uninstall.sh`.
- **`dmem-priority/` has a separate ownership boundary.** Root
  `install.sh`/`uninstall.sh` and `scripts/*` never reference `dmem`. Its installer
  copies the shared `power/optimizulina.py` into its own
  `/usr/local/lib/dmem-priority/` directory; root install keeps a separate copy under
  `/usr/local/lib/tm2119-power/`.
- **`openspec/changes/archive/` is history.** Archived changes may mention old paths
  and layouts; current docs and `openspec/specs/` describe the current behavior.
- **State lives outside the repo.** Runtime state is under `/run/tm2119-power` and
  `/var/lib/tm2119-power`; user policy is `/etc/tm2119-power/policy.conf`. See
  [`../architecture/install-and-state.md`](../architecture/install-and-state.md).
- **`dmem` full accounting reset needs a reboot.** See
  [`../operations/laptop-state.md`](../operations/laptop-state.md) and
  [`../operations/dmem-game-vram-priority.md`](../operations/dmem-game-vram-priority.md).
