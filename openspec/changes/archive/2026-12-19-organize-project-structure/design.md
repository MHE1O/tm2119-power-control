# Design

## Context

See `proposal.md` for motivation. The following constraints and facts shape the approach (verified read-only on 2026-12-18):

- **Payload paths are load-bearing.** `install.sh` and `uninstall.sh` resolve `ROOT` from their own location and install from `$ROOT/<dir>/...`; every helper script derives `ROOT` from its directory; many tests hardcode `ROOT / "power"`, `ROOT / "scripts/..."`, `ROOT / "systemd/..."`, `ROOT / "acpi-call"`, and build fixture repositories with the current layout. Keeping these paths stable is the main safety property of this change.
- **Doc tests currently target `README.md` directly.** `tests/test_docs.py` asserts: config keys and defaults from `PolicyConfig().to_dict()` in the README config table; required behavior phrases and commands; forbidden removed-Mesa strings; and that the README status sample equals `format_policy_status`. `tests/test_acpi_provision.py` asserts automatic-provisioning and MOK strings in the README. `tests/test_install.py` scans the README for removed Mesa references. There are 298 tests; `python3 -m unittest discover -s tests` passes in ~16 s.
- **OpenSpec behavior truth is stale.** `openspec/specs/` has four capabilities, last synced with `cleanup-and-bugfixes` (Dec 15). `automatic-acpi-call-module` and `use-fixed-distro-radv` are complete (15/15 and 13/13 tasks), validate cleanly, and are unarchived; their deltas (DKMS provisioning, service-start self-heal, fixed distribution RADV provisioning, per-path hashes, legacy retirement) are not in the main specs. Their change folders reference the pre-reorganization layout.
- **`dmem-priority` is live but only documented here.** The root service `dmem-priority.service` is enabled and active. Its daemon source `/usr/local/sbin/dmem-priority` (5,885 bytes), unit `/etc/systemd/system/dmem-priority.service`, and config `/etc/dmem-priority.conf` exist only on disk; the repo holds only `dmem-game-vram-priority.md`. Root `install.sh`/`uninstall.sh` do not reference it.
- **`.build/` is a 770 MB ignored cache.** `power-profiles-daemon` (clone plus `_build`) is used by `scripts/build-install-power-profiles-daemon.sh`; `tm2119-runtime.aml` is produced by `install.sh`. The Mesa trees (`mesa-26.2.6`, `mesa-26.2.6-radv`, `mesa-26.2.6-radv-i686`, `mesa-26.2.6.tar.xz`, `mesa-i686.cross`) total ~767 MB and are referenced nowhere in code, docs, or OpenSpec after the fixed-distro RADV change.
- **User decisions (2026-12-18):** adopt `dmem-priority` into this repo as a component; keep installed payload directories at the root; slim README to a landing page with the user guide under `docs/user/`; sync and archive the two completed Dec 17 changes before moving docs; leave out-of-repo crash-archive material untouched and unlinked; capture this design as an OpenSpec change.
- **Ordering with Optimizulina (2026-12-19):** the active `optimizulina-fullscreen-scaling` change was captured before this implementation and is deliberately separate. This change lands first (docs structure, link/test guards, `dmem-priority/` component, archives). The Optimizulina change then adds `docs/architecture/optimizulina.md`, updates README/docs index/config/usage/status and implements unified detection + fullscreen scaling on top. This change must not create Optimizulina docs or archive that active change; its link/reachability test covers the docs this branch actually creates.

## Goals / Non-Goals

**Goals:**

- One home per fact: durable behavior in `openspec/specs/` after the archive step; human explanation in `README.md` + `docs/`; executable checks in `tests/`; change rules in `docs/maintenance/`.
- A maintainer can find the repo map, test command and baseline, which files/tests/docs/specs a given change touches, how to edit the instructions safely, and how to deploy/verify/roll back.
- `dmem-priority` daemon, unit and config are versioned and recoverable from the repo, with an ownership boundary that keeps root power-control install/uninstall away from it.
- Documentation tests follow the content they assert; a relative-link/reachability check keeps navigation honest; the full suite stays green.
- Stale unreferenced `.build` Mesa trees are removed only after verification; cache and branch cleanup are documented.

**Non-Goals:**

- Wrapping payload directories under `src/` (deferred; would touch install/uninstall, script `ROOT` resolution, script fixtures, and many test paths).
- Any change to runtime behavior, policy/config keys, D-Bus/OSD APIs, systemd units, installer destinations, ACPI/DKMS, RADV, side effects, or the test sandbox contract.
- Changing `openspec/config.yaml` workflow configuration, or adding capability spec deltas for this docs/tooling change.
- Moving, copying, or linking the older out-of-repo crash archive (or any other out-of-repo history).
- Installing, reinstalling, restarting, disabling, or rebooting any live service (power-control or dmem) during this change.

## Decisions

### D1. Documentation split and content mapping

`README.md` becomes a landing page: what the project is, component table, quick install/usage/uninstall, model warning, and a docs index. Deep content moves to `docs/`:
 
 The active `optimizulina-fullscreen-scaling` change adds `docs/architecture/optimizulina.md` and links it from the landing index after this layout lands; this change leaves the docs tree and link test ready for that addition and does not create the file itself.

```text
docs/
  user/
    installation.md      # prerequisites, install, post-install, ACPI recovery/MOK, updates, uninstall
    configuration.md     # policy.conf, full key/default/range table, extension settings UI
    usage.md             # hotkey/GNOME/CLI/OSD/notifications, status sample, behavior rules, side effects
    troubleshooting.md   # ACPI/MOK, RADV, PPD, logs, recovery
  architecture/
    overview.md          # component/module map, event flow, capability-to-spec map
    firmware-hotkey-ppd.md  # EC/HAC1 path, generic-netlink/hotkey sync, PPD compatibility and holds
    radv-cu-fix.md       # Rembrandt fix, detection/provisioning, per-path hashes, retirement
    install-and-state.md # install/uninstall/migration sequence, repo->installed path map, state files, rollback
  maintenance/
    repo-map.md          # every top-level dir/file: purpose, installed?, owner
    testing.md           # command, baseline, optional deps, env overrides, per-file map, how to add tests
    changing-the-project.md  # change recipes/checklists: if X changes, touch Y
    documentation.md     # doc hierarchy, doc tests, how to edit instructions, style/wrapping
    openspec.md          # lifecycle, sync/archive, skip_specs, archive immutability
    build-and-cleanup.md # .build contents/regeneration, safe cleanup, branch hygiene
    rollout-and-rollback.md  # preflight, deploy, verify, rollback on the laptop; safety boundaries
  operations/
    laptop-state.md      # dated deployed state + health checks for both components
    dmem-game-vram-priority.md  # moved full dmem design/management/rollback doc
```

Content mapping from the current `README.md` (no behavior text is dropped):

| Current README content | New home |
|---|---|
| Title/intro/features (lines 1-24) | `README.md` landing (condensed) + `docs/architecture/overview.md` |
| Installation, ACPI module recovery, kernel/Mesa update guidance (25-78) | `docs/user/installation.md`; quick start stays in `README.md` |
| Usage, CLI, service health (80-101) | `docs/user/usage.md`; CLI/status commands also in `README.md` quick start |
| Policy configuration table (102-126) | `docs/user/configuration.md` (config-table test target) |
| Automatic policy/manual selections, PPD holds, low battery, master toggle, activity/inhibition, managed side effects (128-181) | `docs/user/usage.md` (behavior and side-effects sections) |
| Extension settings UI and notifications (183-190) | `docs/user/configuration.md` and `docs/user/usage.md` |
| Status output and sample (192-223) | `docs/user/usage.md` (status-sample test target) |
| Event-driven synchronization (225-236) | `docs/architecture/firmware-hotkey-ppd.md` and `docs/architecture/overview.md` |
| Conflict migration, updates, uninstall (237-252) | `docs/user/installation.md` (operator steps) + `docs/architecture/install-and-state.md` (mechanics/state) |
| Architecture: firmware path, Python modules, hotkey sync, PPD compatibility, RADV, OSD (254-310) | `docs/architecture/{overview,firmware-hotkey-ppd,radv-cu-fix,install-and-state}.md` |
| Power measurements (298-306) | `tools/README.md` (tool moved to `tools/measure-power.sh`) + repo map |
| License (312-314) | `README.md` |

Style rules: wrap prose near 100 columns; keep inline-code spans, commands, and test needles unbroken; one home per fact (other docs link instead of duplicating); relative links only for in-repo targets; every `docs/**/*.md` reachable from `README.md` via relative links.

### D2. Truth hierarchy and OpenSpec sequence

1. Before any docs move, run the OpenSpec archive workflow for both completed changes (`automatic-acpi-call-module`, `use-fixed-distro-radv`), which syncs their deltas into `openspec/specs/` and moves them to `openspec/changes/archive/`. Then run `openspec validate --all --json` and inspect the merged main specs for the DKMS/provisioning and fixed-RADV requirements.
2. Archived changes are history and are not rewritten for the new layout; they may mention old paths. Current docs, not archives, must describe the current repository.
3. This change sets `skip_specs: true` in `.openspec.yaml` (done at capture): no runtime behavior changes, so no capability deltas are invented. The proposal states this opt-out.
4. Future behavior changes use a new OpenSpec change with spec deltas and update docs and tests in the same change. `docs/maintenance/openspec.md` records this lifecycle; `openspec/config.yaml` is left unchanged in this change.
5. Archive this change itself only after implementation and verification (workflow follow-up).

Why archive first: it resolves the stale-spec problem while the layout is still familiar, preserves the active changes' original path references untouched in history, and lets the new docs describe a current `openspec/specs/`.

### D3. Payload stays at the root; dev tooling under `tools/`

- Installed payload stays at the root: `power/`, `scripts/`, `systemd/`, `acpi/`, `acpi-call/`, `gnome-extension/`, `modules-load/`, `patches/`. `install.sh`, `uninstall.sh`, helper scripts, tests, and fixture repos are unchanged in path structure.
- `scripts/measure-power.sh` moves to `tools/measure-power.sh`; add `tools/README.md` with usage/methodology and the note that `tools/` is dev-only and not installed. This is safe: only `README.md` references it; no test, install, or script references it. Update README/docs and verify by grep + `bash -n`.
- A `src/` wrap is deferred. It would require updating ~20 `$ROOT/...` references in `install.sh`, script `ROOT` resolution (some scripts use `../` for `.build`/`patches`), dozens of hardcoded test paths and fixture layouts, plus docs; the safety cost outweighs the cosmetic gain. It can be a separate future change once the doc/test guardrails exist.

### D4. `dmem-priority` as an in-repo component

Component layout:

```text
dmem-priority/
  README.md                # what it is, files, ownership, deploy/update/rollback pointer
  dmem-priority            # byte-for-byte snapshot of /usr/local/sbin/dmem-priority (0755)
  dmem-priority.service    # snapshot of /etc/systemd/system/dmem-priority.service
  dmem-priority.conf       # snapshot of /etc/dmem-priority.conf
  install.sh               # optional, separate installer (never called by root install.sh)
  uninstall.sh             # optional, separate uninstaller (never called by root uninstall.sh)
```

- **Single-home docs:** the full design/management/rollback doc moves from the repo root to `docs/operations/dmem-game-vram-priority.md` and is updated to reference the in-repo component paths and scripts. `dmem-priority/README.md` is a short pointer plus deployment commands, not a copy of the full doc. `docs/operations/laptop-state.md` records the dated live state of both components.
- **Ownership boundary:** root `install.sh`/`uninstall.sh` remain power-control-only and never invoke or reference `dmem-priority/` scripts. The component scripts manage only `/usr/local/sbin/dmem-priority`, `/etc/systemd/system/dmem-priority.service`, and `/etc/dmem-priority.conf`; they never touch power-control files or the out-of-repo archive. Both scripts state that full `dmem` accounting reset needs a reboot and require explicit consent for any live use.
- **Installer behavior:** `install.sh` copies daemon/unit with fixed modes, installs the config only if absent (preserving local config), runs `systemctl daemon-reload`, and enables/starts the service. `uninstall.sh` disables/stops the service, removes the three artifacts, and reloads systemd. Neither script is executed during this change; verification is `bash -n` plus static path checks and review.
- **Snapshot rule:** implementation copies the three deployed files byte-for-byte into `dmem-priority/` (read-only source), verifies `sha256sum` equality, and records provenance (date, source paths, hashes) in the component README and `laptop-state.md`. Deployed files are not modified. The repo copy becomes the maintained source; redeploying it to the live system is a separate, explicitly consented action documented in `rollout-and-rollback.md`.
- **Operations state:** `docs/operations/laptop-state.md` is populated from read-only checks (`systemctl is-enabled/is-active`, `busctl`, file hashes) and notes the exact timestamp. It describes both the power-control stack and the dmem component without linking out-of-repo history.
- **Verification:** no root integration test harness is added for the component in this change; checks are SHA-256 equality, `bash -n dmem-priority/*.sh`, grep that root installers do not reference `dmem-priority`, link/reachability tests, and the full suite. Live files and service state are compared before/after the change to prove no mutation.

### D5. Documentation tests and guards

- `tests/test_docs.py` reads a behavior/command corpus covering `README.md`, `docs/user/*.md`, and `docs/architecture/*.md` (including the fixed-RADV flow tokens that move to `docs/architecture/radv-cu-fix.md`) instead of only README, normalizing whitespace (`re.sub(r"\s+", " ", text)`) so rewrapping does not break assertions. Code/command literals stay unbroken in docs.
- Config keys/defaults are checked against the table in `docs/user/configuration.md`; the sample status block is located in `docs/user/usage.md` and compared to `format_policy_status`.
- Forbidden removed-Mesa tokens are scanned across current human docs (README, `CONTRIBUTING.md`, `AGENTS.md`, `docs/user/**`, `docs/architecture/**`, `docs/operations/**`, `docs/maintenance/**` except an explicit `build-and-cleanup.md` allowlist section, `dmem-priority/README.md`, `tools/README.md`), not historical `openspec/` content. `build-and-cleanup.md` must describe the removed Mesa build flow without suggesting it is still buildable; add a test for that allowlist.
- `tests/test_acpi_provision.py` reads the provisioning/troubleshooting docs (`docs/user/installation.md` + `docs/user/troubleshooting.md`) with the same needles and normalized whitespace.
- `tests/test_install.py` extends its removed-Mesa scan to all current human docs.
- Add a relative-link check (new test module or class, e.g. `tests/test_docs_links.py`): parse Markdown links outside fenced/inline code; skip `http(s):`, `mailto:`, and anchor-only targets; strip fragments; verify each relative target exists; verify every `docs/**/*.md`, `CONTRIBUTING.md`, `dmem-priority/README.md`, and `tools/README.md` is reachable from `README.md` through relative links.
- Keep the test suite flat; `docs/maintenance/testing.md` carries the per-file test map. Record the observed test count/runtime after the change in that guide.

### D6. Maintenance and operational docs content

- `repo-map.md`: annotated top-level tree with zones (installed payload, component, dev tools, docs, OpenSpec, cache), per-path purpose, installer ownership, and pointers to `install-and-state.md` and `testing.md`.
- `testing.md`: `python3 -m unittest discover -s tests`, baseline and runtime, conditional skips (`iasl`, `gjs`, dbus-python/gi), test-only environment overrides used by sandboxed tests, per-file coverage map, how to add tests, and doc/link tests.
- `changing-the-project.md`: recipe table (config key; policy/daemon behavior; D-Bus/OSD; side effects; installed paths/files; RADV; ACPI/DKMS provisioning; docs; dmem component), each listing files, tests, docs, and whether a spec delta is required; plus a definition-of-done checklist (tests, docs, validate, rollout if runtime changed, archive workflow).
- `documentation.md`: doc hierarchy and single-home rule; which tests assert which docs; how to add/move/rename docs (update README index, links, tests, reachability); wrapping/whitespace style; how to update this guide, `CONTRIBUTING.md`, and `AGENTS.md`.
- `openspec.md`: change lifecycle, archive/sync first sequence, `skip_specs` for docs/tooling-only changes, archive immutability, validation commands, and the rule that behavior changes land specs + docs + tests together.
- `build-and-cleanup.md`: `.build` breakdown, what is needed/regenerated (PPD clone/build, generated AML), stale Mesa candidates and the grep-before-delete rule, `.build` never touched during an install, and optional merged-branch cleanup.
- `rollout-and-rollback.md`: preflight (clean tree, full suite, validate), power-control deploy via `./install.sh`, post-deploy checks, rollback strategies (revert commit + reinstall, `./uninstall.sh`, preserved state files), dmem component deploy/rollback only with explicit consent and reboot caveat, and hard safety rules (no reboot, no disabling services, no cgroup changes without consent).
- `docs/operations/laptop-state.md`: dated snapshot and health commands for power-control and dmem.
- `AGENTS.md`: short; hard safety constraints (live dmem service; consent before reboot/disable/cgroup changes), repo map and doc pointers, test/validate commands, doc and OpenSpec rules. It must not contain external-archive pointers.
- `CONTRIBUTING.md`: maintainer quick start and definition-of-done, linking to `docs/maintenance/`; no duplicated deep content.
- `README.md`: landing, components table, quick install/use/uninstall, docs index; all deep reference lives in `docs/`.

### D7. Hygiene

- Before deleting anything in `.build/`, grep code, scripts, tests, docs, and OpenSpec for references. Remove only the unreferenced Mesa trees (`mesa-26.2.6*`, `mesa-i686.cross`); keep `power-profiles-daemon` and the generated AML, and audit `.build/acpi-call` (remove only if unreferenced). Deletion is local cache only; the PPD clone re-fetches over the network and the AML is regenerated by `install.sh`.
- Delete the two local merged feature branches with `git branch -d` only after confirming `git branch --merged main`; no remote push or force operations.
- Out-of-repo crash-archive material is not touched, copied, or referenced; existing pointers in `AGENTS.md` and the moved dmem doc are removed during their rewrites.

## Migration Plan

1. **Baseline (already observed; recheck at start):** `git status` clean; `python3 -m unittest discover -s tests` passes with 298 tests in ~16 s. Record the deployed dmem file hashes and service states read-only.
2. **Truth first:** archive/sync `automatic-acpi-call-module` and `use-fixed-distro-radv` via the OpenSpec archive workflow; run `openspec validate --all --json`; verify main specs mention DKMS provisioning, fixed-RADV provisioning, and legacy retirement.
3. **Docs and tooling:** create `docs/` and `tools/`; move/rewrite README sections using the D1 mapping; write maintenance/operations docs; add `CONTRIBUTING.md`, rewrite `AGENTS.md`; move `measure-power.sh`; retarget doc tests and add the link check; run the full suite.
4. **dmem component:** snapshot deployed files into `dmem-priority/`, add scripts and README, move/update the dmem doc, add `laptop-state.md`; verify hashes, `bash -n`, ownership grep, link tests, full suite.
5. **Hygiene and final verification:** remove verified-stale `.build` Mesa trees; optionally delete merged local branches; run full suite + validate + link/reachability + grep for stale references (`scripts/measure-power.sh`, old README-only assumptions); confirm git status contains only expected paths and that live dmem files/service state are unchanged.

Rollback: every step is a normal commit; revert the commit(s) or reset the branch selectively. No live system state is modified during the change, so rollback is git-only. `.build` deletion is locally regenerable; branch deletion can be recreated from commits if needed. If any test/doc check fails, fix before proceeding; do not weaken the guard to make it pass.

## Risks / Trade-offs

- **[Hidden path coupling]** Tests and scripts hardcode payload paths and fixtures → keep payload at root; move only `measure-power.sh` (verified unreferenced); run the full suite after every group.
- **[Content loss while splitting README]** → the D1 mapping covers every README section; implementation audits each heading against its destination; behavior/command needles remain in docs and are asserted by retargeted tests.
- **[Doc tests silently weakened]** → preserve the same config-table, behavior-string, status-sample, and forbidden-content checks; normalization only allows line wrapping; add link/reachability checks rather than removing coverage.
- **[dmem repo copy drifts from live service]** → byte-for-byte snapshot with SHA-256 verification; provenance recorded; live files untouched; repo copy declared canonical only for future changes and redeploy requires explicit consent.
- **[New component scripts could misbehave if run]** → separate from root installers, never executed against the live system during this change; add a sandboxed fake-root/fake-`systemctl` test where practical plus `bash -n` and static ownership checks; document consent and reboot caveat; live deployment is a separate user-approved action. The optional installer behavior is tooling outside spec deltas; the later `optimizulina-fullscreen-scaling` change owns dmem runtime behavior.
- **[Archive merge surprises main specs]** → use the OpenSpec archive workflow, inspect merged requirements, and run `openspec validate --all` before moving docs; if sync conflicts, resolve before continuing.
- **[Slim README hides important info]** → landing keeps quick install/use and a complete docs index; reachability test guarantees every doc is linked from `README.md`.
- **[Link check false positives]** → ignore fenced/inline code, external URLs, `mailto:`, and anchor-only links; test only relative file links and reachability.
- **[Stale `.build` deletion removes something needed]** → grep-before-delete; keep PPD clone/build and generated AML; audit `acpi-call`; deletion is local and regenerable.

## Open Questions

None. The key choices were resolved with the user on 2026-12-18: adopt dmem as an in-repo component, keep payload at the root, slim README into `docs/user/`, sync/archive completed changes first, leave out-of-repo history untouched and unlinked, and capture this design as an OpenSpec change.
