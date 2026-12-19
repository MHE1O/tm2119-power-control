# Contributing

Thanks for helping maintain TM2119 Power Control. This page is the short maintainer
quick start; deep guidance lives under [`docs/maintenance/`](docs/maintenance/).

## Quick start

```sh
git clone https://github.com/MHE1O/tm2119-power-control.git && cd tm2119-power-control
python3 -m unittest discover -s tests
openspec validate --all --json
```

Run the test suite and OpenSpec validation locally before opening a change. Nothing
in the test suite should touch the live system, services, cgroups, drivers, or the
out-of-repo archive.

## Read before changing

- [`docs/maintenance/repo-map.md`](docs/maintenance/repo-map.md): every top-level
  path, its purpose, and whether it is installed.
- [`docs/maintenance/testing.md`](docs/maintenance/testing.md): test commands, runtime
  baseline, sandbox overrides, and the per-file test map.
- [`docs/maintenance/changing-the-project.md`](docs/maintenance/changing-the-project.md):
  recipe table (files, tests, docs, specs) and the definition of done.
- [`docs/maintenance/documentation.md`](docs/maintenance/documentation.md): doc homes,
  doc-test assertions, link rules, and writing style.
- [`docs/maintenance/openspec.md`](docs/maintenance/openspec.md): OpenSpec lifecycle,
  sync/archive rules, and `skip_specs`.
- [`docs/maintenance/rollout-and-rollback.md`](docs/maintenance/rollout-and-rollback.md):
  preflight, deploy, verification, and rollback — live rollout is always a separate,
  explicitly consented step.
- [`AGENTS.md`](AGENTS.md): the short agent/automation guide, including the live
  `dmem-priority` safety constraints.

## Definition of done

- Focused tests added/updated and `python3 -m unittest discover -s tests` passes.
- Docs updated in the same change (user, architecture, maintenance, and/or operations
  as applicable); config keys/defaults stay in `docs/user/configuration.md` and the
  status sample in `docs/user/usage.md`; new docs are linked from `README.md`.
- Behavior changes include OpenSpec spec deltas; pure docs/tooling changes may use
  `skip_specs: true`. `openspec validate --all --json` passes.
- No live system, service, cgroup, driver, or out-of-repo changes; root
  `install.sh`/`uninstall.sh` remain power-control-only and never manage
  `dmem-priority`.
- Completed changes are archived with the OpenSpec workflow after review; never
  archive another active change.

See [`docs/maintenance/changing-the-project.md`](docs/maintenance/changing-the-project.md)
for the full checklist and safety guardrails.
