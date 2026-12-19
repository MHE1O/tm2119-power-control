# Proposal

## Why

The repository works, but its knowledge and structure have not kept pace with it. A 42 KB README (314 lines, 61 lines over 200 characters) is the only manual and is invisibly coupled to test assertions; there is no maintainer guide, repository map, installed-path/state reference, or change checklist; the two completed Dec 17 changes (`automatic-acpi-call-module`, `use-fixed-distro-radv`) were never synced/archived, so `openspec/specs/` still describes pre-DKMS and pre-fixed-RADV behavior; the live `dmem-priority` root service is recorded only as a document while its daemon, unit and config exist only on disk; and dev-only tooling plus 770 MB of stale build cache sit beside installed payload with no map. This makes the project hard to navigate, easy to document incorrectly, and risky to change without hidden knowledge.

## What Changes

- **Repair behavior truth first**: sync and archive the two completed changes so `openspec/specs/` matches the shipped DKMS and fixed-distribution RADV behavior before any documentation moves.
- **Split documentation by audience**: turn `README.md` into a short landing page, quick start and docs index; move user reference to `docs/user/`; move internals to `docs/architecture/`; add `docs/maintenance/` (repo map, testing, change map/checklists, documentation rules, OpenSpec workflow, build/cleanup, rollout/rollback); add `CONTRIBUTING.md` and a short `AGENTS.md`.
- **Adopt `dmem-priority` as an in-repo component**: move its doc to `docs/operations/`, add `dmem-priority/` containing a byte-for-byte snapshot of the live daemon, unit and config plus a component README and separate optional install/uninstall scripts; add `docs/operations/laptop-state.md`. Root `install.sh`/`uninstall.sh` stay power-control-only and never touch the component; the live service is not modified or restarted by this change.
- **Keep installed payload paths stable**: `power/`, `scripts/`, `systemd/`, `acpi/`, `acpi-call/`, `gnome-extension/`, `modules-load/` and `patches/` stay at the repository root so install/uninstall and the test suite keep their paths. Only the dev-only `scripts/measure-power.sh` moves to `tools/measure-power.sh`.
- **Retarget documentation tests and add guards**: check config keys/defaults, required behavior/commands, the status sample and removed-Mesa exclusions in the docs where they now live (whitespace-normalized); add a relative-link check; scan all current docs for forbidden stale content.
- **Document and perform limited hygiene**: document `.build/` contents/regeneration and remove only verified-unreferenced stale Mesa trees; optionally delete merged local feature branches. Out-of-repo material such as historical crash archives is not moved, copied, or linked.
 - **Coordinate with the active Optimizulina change**: `optimizulina-fullscreen-scaling` is captured and remains active while this change lands. This change owns repository organization, docs structure, tests/link guards, and dmem component adoption; that separate change adds `docs/architecture/optimizulina.md` and the Optimizulina runtime/config/status/scaling documentation on top of this layout. It is not archived by this change.
- **Out of scope**: no runtime behavior, config-key, D-Bus/OSD, installer destination, systemd, ACPI, RADV, or side-effect changes; no payload move under `src/`; no `openspec/config.yaml` change; no live-system reconfiguration, service restart, or reboot.

## Capabilities

### New Capabilities

None. This is a repository organization, documentation, and tooling change with no spec-level behavior change. `.openspec.yaml` sets `skip_specs: true`, so no capability spec delta is created.

### Modified Capabilities

None.

## Impact

- **Docs**: `README.md`, `AGENTS.md`, new `CONTRIBUTING.md`, new `docs/{user,architecture,maintenance,operations}/`, `dmem-game-vram-priority.md` moved out of the root, `dmem-priority/README.md`.
- **Tests**: `tests/test_docs.py`, `tests/test_acpi_provision.py`, `tests/test_install.py`, plus a new relative-link test (or test class).
- **Tooling/component**: new `dmem-priority/` (source snapshot, unit, config, optional install/uninstall), new `tools/measure-power.sh`, removal of verified-stale `.build/mesa-*` artifacts; `scripts/measure-power.sh` removed from its current path.
- **OpenSpec**: the two completed changes archived first; this change itself is spec-less and is archived as a workflow follow-up.
 - **OpenSpec**: the two completed changes archived first; this change itself is spec-less and is archived as a workflow follow-up; the active `optimizulina-fullscreen-scaling` change is separate and remains active.
- **Live system**: unchanged. No `install.sh`/`uninstall.sh` run, no service or cgroup change, no reboot; deployed dmem files are read for snapshot only.
