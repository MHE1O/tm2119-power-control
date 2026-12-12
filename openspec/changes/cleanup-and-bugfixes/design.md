# Design

## Context

See proposal.md for motivation. Relevant current state:

- `scripts/tm2119-cu-fix.sh` was refactored from single-driver to multi-driver (64-bit + i686, classified via `file` output in `driver_entries`). The refactor introduced the silent-partial-failure and false-restore bugs; on the developer machine both drivers are installed and patched (`/usr/lib64/...` 64-bit, `/usr/lib/...` i386 on Fedora/Nobara), and `tm2119-cu-fix check` exits 0.
- `install.sh` recompiles the SSDT with `iasl -p "$ROOT/acpi/tm2119-runtime"` on every install, overwriting the checked-in AML in the working tree (verified currently byte-identical to the checked-in copy).
- The worktree contains an uncommitted, unrelated-in-diff fix set (+317/-94) plus untracked `tests/test_install.py`; this change builds on it, so it must be baselined first for the diff to stay reviewable.
- Fn+K timing race (added 2026-12-13): the daemon's WMI path sleeps a fixed 0.55s after EVFN=0x16, then unconditionally calls `handle_hotkey` with a single STNM read (`power/tm2119_power/system.py:226-232`) — only ~50ms margin over the firmware `_Q24` 500ms wait, and no `stnm != last_stnm` check (the polling path at `:244` has one). Reproduced by simulation with the real `ProfileController`: firmware settling at 0.8s makes press #1 re-apply/re-announce the current profile (Eco) and swallow the press, matching the reported symptom (profile stayed on Eco; second press worked). The currently-running external `tm2119-hotkeyd` poller is change-guarded and read-only, so it cannot explain a swallowed press by itself; the fix targets this repo's daemon.

## Goals / Non-Goals

**Goals:**

- Make `tm2119-cu-fix` exit codes tell the truth per-driver: any affected driver left unpatched/skipped is a failure; restore never claims "no rollback needed" without verification.
- Remove install-time writes into the repo tree and stale-artifact traps in the Mesa build.
- Archive repo-root junk reversibly, and add tests covering the new multi-driver branches.
- Make Fn+K handling wait for an actual STNM change before applying/announcing, eliminating the swallowed-press/false-OSD race.

**Non-Goals:**

- No change to profile values/semantics, ACPI/HAC1 application, PPD patch, GNOME extension behaviour, or systemd ordering. The Fn+K fix changes only *when* STNM is read after a hotkey event, not what profile is applied for a given STNM.
- No packaging refactor (still `cp` + `PYTHONPATH`), no CI setup, no removal of dead ACPI methods or `apply` command — those are the deferred "Scope B" items listed in the proposal.

## Decisions

### 1. Aggregate per-driver failures instead of aborting on the first

`fix` and `check` process every driver from `driver_entries`, record per-driver status, and exit non-zero if any affected driver is unpatched or skipped. Alternatives considered: abort-on-first-failure (rejected: leaves later drivers unnecessarily unpatched and makes the error depend on path ordering); warn-only with exit 0 (rejected: that is the current bug — the service `ExecStartPre` cannot distinguish success from a skipped driver).

### 2. Restore verifies state by hash, never by assumption

Per driver, `restore` decides from hashes only:

- driver hash == backup hash → stock already in place, no-op success;
- driver hash == patched-payload hash and backup exists and differs from payload → restore backup, verify, success;
- payload missing and driver hash != backup hash → cannot prove the driver is stock → fail with an explicit "cannot verify, patched payload missing" message (uninstall already tolerates this with a warning and continues).

Alternative: infer stock-ness from mtime/package ownership (rejected: fragile across distros, and the hash comparison against the backup is already available).

### 3. Service strictness follows `fix` exit codes

`ExecStartPre=/usr/local/bin/tm2119-cu-fix fix` stays strict: a missing payload on an affected machine fails service start with a clear journal message instead of silently running with an unpatched driver. Trade-off acknowledged: on a machine with a 32-bit RADV driver but no i686 payload, power-profile sync would refuse to start until the payload is built, whereas today it starts degraded. Machines without a 32-bit driver are unaffected (`driver_entries` only yields installed drivers). Alternative considered: `ExecStartPre=-...` ignore-failure prefix (rejected: reintroduces the silent-degradation bug this change fixes). If the approver prefers warn-only service behaviour, that changes the `radv-cu-fix` spec's exit-code contract and must be decided before specs are written.

### 4. Single source of truth for the SSDT: the DSL

Compile `acpi/tm2119-runtime.dsl` to `.build/tm2119-runtime.aml` during install and install from there; delete the checked-in `acpi/tm2119-runtime.aml`. Install dependencies (`acpica`) are installed before this step on all three distros, so `iasl` is always available at install time; a fallback copy is therefore unnecessary. Alternative: keep the checked-in AML and add a test asserting it matches a fresh compile (rejected: preserves a duplicate artifact that install ignores).

### 5. Mesa build never pairs a new 64-bit payload with a silent stale i686 payload

Distinguish intentional skip (`--no-i686` / `TM2119_BUILD_I686=0`) from attempted-but-failed/skipped-for-missing-deps i686 builds (currently both collapse to `I686_BUILT=0`):

- Intentional skip → remove any stale i686 payload so `check` reports the 32-bit driver honestly.
- Attempted and failed → keep the previous payload only with an explicit loud warning (and the existing "keeping…" message upgraded to name the version mismatch risk); never present it as freshly built.

Downloads go to a temporary file, are checksum-verified, then renamed into place; a checksum failure deletes the partial archive and fails with instructions instead of poisoning every later run.

### 6. Install only Python sources

Replace `cp -a power/tm2119_power` with installing `*.py` files only (e.g. `install -m 0644 "$ROOT"/power/tm2119_power/*.py "$dest/"`), so `__pycache__` from the dev tree never reaches `/usr/local/lib`.

### 7. Baseline commit and reversible junk archival

Order of operations in tasks: (1) review and commit the pre-existing WIP as its own baseline commit — not authored by this change; (2) move root junk (`session-*.json`, `desktop-crash-analysis.md`, `diagnostics/`) to an archive location outside the repo (exact path: open question below) rather than deleting outright, so archival is reversible; (3) bug fixes + tests. `.build/` stays gitignored build cache and is not archived from the repo's perspective.

### 8. Hotkey path waits for an STNM change instead of trusting a fixed sleep

After EVFN=0x16, poll `get_stnm()` at a short interval (tens of ms) until it differs from `last_stnm`, with a bounded total timeout (~2s, comfortably above the firmware's ~500ms `_Q24` wait plus jitter); only then call `handle_hotkey(new_stnm)`. On timeout with no change, skip handling entirely — no `apply_profile`, no OSD — and let the normal polling branch continue as the safety net (it already change-guards). Alternatives considered: a longer fixed sleep (rejected: slows every press and is still a race with an unbounded firmware delay); dropping the WMI fast path and relying only on the 0.5s polling loop (rejected: higher and variable latency, and loses the EVFN=0x16 filter); guarding inside `ProfileController.handle_hotkey` (rejected: the controller is stateless and does not know `last_stnm`; the daemon owns that state). Trade-off: a spurious event now occupies the daemon loop for up to the timeout instead of 0.55s — bounded and rare, and GNOME polling resumes immediately after.

## Risks / Trade-offs

- [Strict `fix` exit code blocks service start on machines missing a payload] → Mitigation: only affected-topology machines with an installed driver and missing payload are affected; failure message names the missing payload and the rebuild command. See Decision 3 for the warn-only alternative.
- [Deleting the checked-in AML breaks anyone installing from a tree without `iasl` until deps run] → Mitigation: deps install (`acpica`/`acpica-tools`) precedes compilation in `install.sh` on pacman/dnf/apt.
- [Removing a stale i686 payload on intentional skip leaves 32-bit games on stock RADV] → Mitigation: that is the honest state `check` already reports; the previous behaviour hid it behind a stale payload of a different Mesa version than the 64-bit driver.
- [Baseline WIP commit bundles unrelated fixes with this cleanup if done carelessly] → Mitigation: commit WIP first, as its own commit, before any change-local edits.
- [Hotkey wait timeout delays GNOME-change handling during the wait] → Mitigation: timeout is bounded (~2s) and only entered on a genuine Fn+K event; the previous code already blocked for 0.55s on the same path.

## Migration Plan

1. Commit pre-existing WIP as baseline (separate commit, reviewed by the repo owner).
2. Move junk to the agreed archive location outside the repo; verify `git status` shows only intentional changes.
3. Apply bug fixes and tests; run `python3 -m unittest discover -s tests`.
4. On a TM2119 machine: re-run `./install.sh`, confirm `tm2119-cu-fix check` exits 0, `systemctl is-active tm2119-power-profile.service power-profiles-daemon.service`, `tm2119-power-profile status`, and repeated Fn+K presses each advance the profile exactly once with no same-profile OSD repeat.
5. Rollback: revert the change's commits; stock RADV backups in `/var/lib/tm2119-power/backup/` are untouched by the fixes, and archived junk can be moved back.

## Open Questions

Resolved during exploration (2026-12-13):

- Service strictness (Decision 3): **strict** non-zero `fix` confirmed; spec written accordingly.
- Checked-in AML removal (Decision 4): **remove it** confirmed.
- Baseline WIP: **owner commits first**, before implementation of this change.
- Fn+K stale-read fix scope: **added to this change** (rather than a separate change), per owner decision 2026-12-13; new `power-profile-sync` capability added to the proposal and specs accordingly.
- Archive destination for root junk: junk totals ≈4.7M (diagnostics 3.5M, session transcript 1.2M, analysis 8K) against 44G free, so storage is not a factor. Tasks encode *move outside the repo* (reversible) as the default; delete-outright remains available at approval time. Whether any of `diagnostics/` belongs in-repo under `docs/` is still open for the approver and does not change the spec.
