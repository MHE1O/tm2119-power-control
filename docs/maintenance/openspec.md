# OpenSpec workflow

This project uses OpenSpec (`spec-driven` schema) to keep durable behavior truth in
`openspec/specs/` and capture each change under `openspec/changes/`. OpenSpec
configuration lives in `openspec/config.yaml` (currently stock; project context is
optional) and `.openspec.yaml` in each change directory.

## Lifecycle

1. **Propose/plan:** create a change under `openspec/changes/<change>/` with a
   `proposal.md`, `design.md`, `tasks.md`, and delta specs (`specs/<capability>/spec.md`)
   for behavior changes. `openspec new change <name>` scaffolds the directory;
   `.openspec.yaml` records the schema and creation date.
2. **Implement:** follow the change's `tasks.md` (typically with the
   `openspec-apply-change` workflow). Check off tasks as behavior lands. Keep code,
   tests, docs, and specs coherent in the same change.
3. **Verify:** run the full test suite and `openspec validate --all --json`. Review
   the diff against proposal/design/tasks.
4. **Archive:** after review, archive the completed change so its delta specs merge
   into `openspec/specs/<capability>/spec.md`. The change directory moves to
   `openspec/changes/archive/YYYY-MM-DD-<change>/` (if the change name already starts
   with a date prefix, that prefix is kept; dates are not stacked).

## Archive and sync rules

- Use the OpenSpec archive workflow or `openspec archive <change> --yes --json`; it
  validates, merges delta specs into the main specs, and moves the change folder to
  the archive. Do not hand-move a change directory or hand-edit `openspec/specs/` for
  a change without keeping the delta/main-spec contract.
- **Archive behavior truth first when it is stale.** In this repository,
  `automatic-acpi-call-module` and `use-fixed-distro-radv` were archived on 2026-12-19
  before the documentation split, so `openspec/specs/` now contains the DKMS
  `acpi_call` provisioning, fixed-distribution RADV provisioning, per-path fixed
  hashes, and legacy-retirement requirements.
- **Archived changes are immutable history.** They may reference old paths/layouts
  (including pre-reorganization docs); do not rewrite them to match the current
  layout. Current docs and `openspec/specs/` describe the current repository.
- **Never archive another active change.** A change that is still being implemented
  (for example a separately captured feature change) stays active; only its owner
  archives it.
- **MODIFIED requirements replace the whole requirement block.** When writing or
  syncing a `MODIFIED Requirements` delta, copy every current scenario from
  `openspec/specs/<capability>/spec.md` into the modified block and add/change only
  what the change owns. Omitting an existing scenario makes validation fail (and
  archive refuses to drop scenarios).
- **Stale active deltas after an archive:** if syncing a delta adds/changes a
  scenario on a requirement that another active change also `MODIFIED`s, that active
  change's block can become stale and `openspec validate --all` will flag it. Either
  coordinate with the active change's owner or make the minimal mirror sync of the
  affected block (copying all current scenarios) without archiving or otherwise
  changing that active change; record the decision.
- **Behavior changes land specs + docs + tests together.** A change that alters
  externally visible behavior adds/updates specs, updates user/architecture docs and
  doc tests, and adds/updates unit/sandbox tests.

## `skip_specs` for docs/tooling-only changes

Set `skip_specs: true` in the change's `.openspec.yaml` (and state it in the
proposal) only when the change has **no spec-level behavior changes** and no
capability deltas — for example a repository organization/documentation/tooling
change such as `organize-project-structure`. Validation reports an INFO note that
`skip_specs` is set and zero deltas are accepted; do not invent capability deltas to
silence it. If such a change is later found to alter runtime behavior, add proper
spec deltas instead of leaning on `skip_specs`.

## Commands

```sh
openspec list --json                                   # active changes and task counts
openspec status --change <name> --json                 # artifact completion/planning root
openspec instructions apply --change <name> --json     # apply instructions and task progress
openspec validate --all --json                         # validate all specs and changes
openspec archive <name> --yes --json                   # archive after completion/review
```

Validation must pass for all specs and active changes before archiving or landing a
change. `openspec list --json` should show only intended active changes; archived
changes no longer appear there.

## Current state

- Main specs in `openspec/specs/`: `activity-power-policy`, `power-policy-installation`,
  `power-profile-sync`, `radv-cu-fix`.
- Archived changes under `openspec/changes/archive/` include earlier completed
  changes plus `2026-12-19-automatic-acpi-call-module` and
  `2026-12-19-use-fixed-distro-radv`.
- `organize-project-structure` is the docs/tooling/organization change with
  `skip_specs: true`; archive it as a follow-up after review and verification.
