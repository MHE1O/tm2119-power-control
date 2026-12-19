# Documentation guide

This page defines where documentation lives, which tests assert it, and how to edit
or move docs without breaking navigation or coverage.

## Hierarchy and single-home rule

1. **Durable behavior** belongs in `openspec/specs/`; change history lives in
   `openspec/changes/` (archived changes are immutable). See [`openspec.md`](openspec.md).
2. **Human explanation** starts at `README.md` (landing page, quick start, docs index)
   and lives under `docs/`:
   - `docs/user/`: operator reference — installation, configuration, usage,
     troubleshooting.
   - `docs/architecture/`: internals — overview, firmware/hotkey/PPD, RADV, install and
     state.
   - `docs/maintenance/`: maintainer guides — repo map, testing, change recipes,
     documentation, OpenSpec, build/cleanup, rollout/rollback.
   - `docs/operations/`: dated live-record docs — laptop state and `dmem` design/
     management.
3. **Change rules** belong in `docs/maintenance/`; `CONTRIBUTING.md` and `AGENTS.md`
   are short entry points that link there.
4. **Executable checks** belong in `tests/`; behavior docs and tests change together.

One home per fact: put the fact in its owning doc and link to it from other docs
instead of duplicating the same detail in several places. In particular, config keys
and defaults live in `docs/user/configuration.md`; the status sample lives in
`docs/user/usage.md`; fixed-RADV flow details live in `docs/architecture/radv-cu-fix.md`;
installed paths and state live in `docs/architecture/install-and-state.md`; and the
live dmem record lives in `docs/operations/dmem-game-vram-priority.md`.

## Which tests assert which docs

| Test | Docs asserted | What it checks |
| --- | --- | --- |
| `tests/test_docs.py` | `README.md`, `docs/user/*.md`, `docs/architecture/*.md` | Behavior and command needles across the combined corpus (whitespace-normalized); config keys/defaults against the table in `docs/user/configuration.md`; fixed-RADV flow tokens (including in `docs/architecture/radv-cu-fix.md`) and forbidden stale Mesa tokens; status sample in `docs/user/usage.md` matches `format_policy_status` |
| `tests/test_acpi_provision.py` | `docs/user/installation.md`, `docs/user/troubleshooting.md` | Automatic ACPI/DKMS provisioning/recovery needles and absence of stale pre-DKMS wording |
| `tests/test_install.py` | Current human docs (see below) | Removed-Mesa strings are absent except in the explicit `docs/maintenance/build-and-cleanup.md` allowlist; `build-and-cleanup.md` states the old flow is removed/not buildable; `install.sh`/`uninstall.sh`/`scripts/common.sh` keep no old Mesa-build references |
| `tests/test_docs_links.py` | `README.md`, `AGENTS.md`, `CONTRIBUTING.md`, `docs/**/*.md`, `dmem-priority/README.md`, `tools/README.md` | Every relative link target exists (links outside fenced/inline code; external URLs, `mailto:`, and anchor-only links skipped); every doc/README under `docs/`, plus `CONTRIBUTING.md`, `AGENTS.md`, `dmem-priority/README.md`, and `tools/README.md`, is reachable from `README.md` through relative links |
| `tests/test_dmem_component.py` | `dmem-priority/` scripts/docs | Sandboxed fake-root/fake-`systemctl` install/uninstall behavior; root `install.sh`/`uninstall.sh`/`scripts/*` never reference `dmem` |

Current human docs scanned for removed Mesa strings are `README.md`, `CONTRIBUTING.md`,
`AGENTS.md`, `docs/user/**`, `docs/architecture/**`, `docs/operations/**`,
`docs/maintenance/**` (except `build-and-cleanup.md`), `dmem-priority/README.md`, and
`tools/README.md`. Archived OpenSpec changes are history and are not scanned or
rewritten.

## Adding, moving, or renaming docs

1. Put the doc in the right `docs/` zone and give it a clear title.
2. Add/update its link in the `README.md` docs index so it is reachable from the
   landing page (the link/reachability test enforces this).
3. Update relative links in docs that referenced the old path; keep links relative
   (no leading `/` for in-repo targets) and do not link files inside fenced or inline
   code examples.
4. Update any test that reads the old path (the table above) and keep all behavior
   needles when moving content; whitespace normalization is allowed, weakening
   assertions is not.
5. Update `docs/maintenance/repo-map.md` if a top-level file/directory changed, and
   `docs/maintenance/testing.md` if a test module was added or renamed.
6. Run the full suite plus `openspec validate --all --json`.

## Writing style

- Wrap prose near 100 columns. Keep inline-code spans, commands, and test needles
  unbroken; doc tests normalize whitespace (`re.sub(r"\s+", " ", text)`), so
  rewrapping prose is safe as long as code/command literals stay exact.
- Use relative Markdown links for in-repo targets; use plain text or links for
  external URLs. Anchor-only links and `mailto:` are ignored by the link test.
- Keep config table rows on one line: `| \`key\` | \`default\` | ... |`.
- Keep the status sample in a fenced `text` block exactly matching the formatter
  output in `docs/user/usage.md` (the test extracts the block after `GNOME
  ActiveProfile:`).
- Do not mention or link out-of-repo history/archives; durable knowledge lives in the
  repository.

## Editing `CONTRIBUTING.md`, `AGENTS.md`, and this guide

- `CONTRIBUTING.md` is a short maintainer quick start and definition of done that
  links to `docs/maintenance/`; do not duplicate deep content there.
- `AGENTS.md` is a short agent guide: live `dmem` safety constraints (do not reboot,
  disable services, or modify cgroups/live files without user consent; point to
  `docs/operations/dmem-game-vram-priority.md`, `docs/operations/laptop-state.md`,
  and `dmem-priority/README.md`), repo-map/test/validate commands, and doc/OpenSpec
  rules. It must not contain a full dmem status dump or out-of-repo archive pointers.
- Update this guide when doc homes, assertions, or link/reachability rules change.
