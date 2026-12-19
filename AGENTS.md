# Agent notes — TM2119 Power Control

Short guidance for coding agents working in this repository. The project is
model-specific to the **Xiaomi Book Pro 14 2022 (TM2119 / XMCC2119)**; do not
generalize its hardware assumptions.

## Live `dmem-priority` safety constraints

A **root** service `dmem-priority.service` is installed and expected **enabled and
active** on the laptop. Its live files are `/usr/local/sbin/dmem-priority`,
`/etc/systemd/system/dmem-priority.service`, and `/etc/dmem-priority.conf`; the repo
copy is the `dmem-priority/` component (see
[`dmem-priority/README.md`](dmem-priority/README.md) and the full design/rollback in
[`docs/operations/dmem-game-vram-priority.md`](docs/operations/dmem-game-vram-priority.md)).

- **Do not** reboot, disable/stop/restart services, modify `/sys/fs/cgroup`, change
  drivers, or modify live system files without the user's explicit consent.
- **Do not** run `install.sh`, `uninstall.sh`, or `dmem-priority/{install,uninstall}.sh`
  as part of documentation, test, or review work. Live deployment and `dmem-priority`
  redeployment are separate, explicitly consented actions.
- Root `install.sh`/`uninstall.sh` are power-control-only and must never reference or
  manage `dmem-priority`; component scripts must never touch power-control files.
- Full `dmem` accounting/controller reset needs a reboot; never reboot without
  consent. Recorded live state/hashes:
  [`docs/operations/laptop-state.md`](docs/operations/laptop-state.md).
- Do not touch or link out-of-repo history/archives; keep durable knowledge in this
  repository.

## Repository map and commands

- Repo map: [`docs/maintenance/repo-map.md`](docs/maintenance/repo-map.md). Docs index:
  [`README.md`](README.md).
- Test: `python3 -m unittest discover -s tests` (includes doc/link/dmem-component
  checks; see [`docs/maintenance/testing.md`](docs/maintenance/testing.md)).
- OpenSpec validation: `openspec validate --all --json`; list active changes:
  `openspec list --json`.
- Change recipes and definition of done:
  [`docs/maintenance/changing-the-project.md`](docs/maintenance/changing-the-project.md).
- Rollout/rollback safety:
  [`docs/maintenance/rollout-and-rollback.md`](docs/maintenance/rollout-and-rollback.md).
- Keep installed payload (`power/`, `scripts/`, `systemd/`, `acpi/`, `acpi-call/`,
  `gnome-extension/`, `modules-load/`, `patches/`) at the repository root; `tools/` is
  dev-only and not installed.

## Documentation and OpenSpec rules

- One home per fact: user behavior in `docs/user/`, internals in `docs/architecture/`,
  maintainer rules in `docs/maintenance/`, live records in `docs/operations/`,
  durable behavior in `openspec/specs/`. Link other docs instead of duplicating.
- Update code, tests, docs, and specs together for behavior changes. Pure
  docs/tooling changes may set `skip_specs: true` in the change's `.openspec.yaml`;
  never invent spec deltas for them.
- Follow [`docs/maintenance/documentation.md`](docs/maintenance/documentation.md) for
  doc-test targets, relative-link rules, reachability from `README.md`, and wrapping
  style. Update doc tests when moving asserted content; do not weaken assertions.
- OpenSpec lifecycle and archive rules:
  [`docs/maintenance/openspec.md`](docs/maintenance/openspec.md). Archived changes are
  immutable history; never archive another active change. If an archive makes an
  active change's `MODIFIED` requirement block stale, make only the minimal mirror
  sync (copying all current scenarios) or coordinate with its owner.
- Never point docs at out-of-repo history/archives, and never present the removed
  Mesa source-build flow as buildable (only
  [`docs/maintenance/build-and-cleanup.md`](docs/maintenance/build-and-cleanup.md)
  records it as historical/removed).
