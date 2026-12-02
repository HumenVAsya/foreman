# F-09: runs that converge, an approve that does not trap, a base that is green

**Status:** implemented 2026-12-02 (owner + Claude, `Foreman-Manual`)
**Part of:** foreman improvements ([F-01 drift](./F-01-drift.md) · [F-04 cycles](./F-04-cycles.md) · [F-08 complete review](./F-08-complete-review.md) · F-09)

## Why

PR-38, PR-39, PR-47 and PR-49 (2026-11-28 … 2026-12-02) showed six holes:

1. **The approve trap.** `approve` writes a docs commit on the PR branch and then merges. When the merge failed (uncommitted change in the main checkout, `main` moved), the docs commit stayed, and the next `approve` refused the branch as "changed after its checks". The workaround was `git reset --hard <checked>` in the worktree. When only `docs/inbox.md` had moved on `main`, foreman demanded a full `--revise` (implementer, gates, review) for a change that cannot affect the code.
2. **Revisions that do not converge.** Every revise sent the whole diff to a reviewer who knew nothing of the previous round. Each round found new majors in code that had not changed, and the owner's notes (`--note`) never reached the reviewer: PR-49 got two "blockers" for following the owner's decision instead of the older spec text. PR-39 needed five runs.
3. **The golden hole.** Golden expectations under `tests/fixtures/` matched `summarize_paths`, so the reviewer saw only their names; an implementer could regenerate them with `--update-golden` and the "expected" output silently became whatever the code produced.
4. **A red base hides failures.** Gates compare against the base commit ("no new failures"). A test that fails on `main` is invisible: every PR inherits it, no gate reports it, nobody fixes it. The single-reviewer config change made CI red this way.
5. **Large reviews were slow.** Parts of a large diff (F-08) were reviewed one after another: 4 parts × ~15 min.
6. **Interrupted runs were invisible.** A run stopped by Ctrl-C, a closed lid or a crash left `in_progress` in `state.json` forever; `status` still showed it as running. A sleeping Mac froze agy mid-run unless the owner remembered `caffeinate -i`.

## What changed

1. **Approve** (`pipeline.approve`)
   - All checks run before anything is written: branch exists, the main checkout is on the base branch and clean, the branch tip is the checked commit.
   - foreman's own docs commit at the tip (its parent is the checked commit) is recognised and dropped instead of refusing the branch. A hand commit still blocks (`--recheck`).
   - `main` moved only in `merge.docs_only_paths` (default `docs/*`, `*.md`): the branch is rebased onto it and merged; no revise. A code change on `main` still needs `--revise`.
   - A failed merge drops the docs commit again, so the next approve starts from the checked commit.
2. **Converging revise** (`agents.previous_review_section`, `agents.limit_to_revision`)
   - The reviewer of a revision gets, before the diff: the owner's notes (they override the spec where they differ), the blocker/major concerns of the previous review, and the files this revision changed. A previous concern that is still there is reported as `NOT FIXED: …`.
   - The first review gets the owner's notes too.
   - Rule enforced by foreman, not trusted: a **new** major in a file this revision did not change becomes minor (`outside the files this revision changed: not blocking, F-09`). Blockers and `NOT FIXED` stay.
   - `reviewer.max_revisions` (default 2): after that many revisions `run --revise` stops and asks the owner to approve, split into a follow-up PR, or reject. `--force` revises anyway.
3. **Golden expectations**
   - Files matching `golden_paths` are always inlined for the reviewer, even when they also match `summarize_paths`.
   - Rewriting an existing golden expectation is a hard override (`golden/snapshot expectations rewritten` → red, never auto-merged).
   - `--update-golden` in an implementer log is an integrity warning; the implementer prompt forbids it and asks for expected files written explicitly.
4. **The base must be green** (`gates.red_base`)
   - After the baseline run, a failure on the base commit triggers one fresh re-run of the base gates (a flaky test passes the second time; the fresh result replaces the cache). A failure that stays stops the run with the list of failures, before the implementer starts.
   - Why the re-run: the first baseline under F-09 (`7121dcb`, a docs-only commit) had `test_prod_scripts::test_run_queue_logs_ticket_ids_for_both_modern_and_legacy_stale_locks` failing once; it passed on the 11 commits before. Flaky, not broken.
   - Known failures can be allowed in `foreman.yaml`:
     ```yaml
     baseline:
       allowed_failures:
         - lint                       # the whole gate may fail
         - unit-tests::*test_flaky*   # fnmatch on the test id
     ```
   - `--force` runs anyway (logged as a warning). The right fix is a small `Foreman-Manual` commit on `main`.
   - This repository allows `lint`: its 124 legacy violations are accepted debt, and the lint gate already counts only new ones.
5. **Parallel review parts:** `reviewer.parallel_parts` (default 3) parts are reviewed at the same time; verdicts and tokens are merged in part order. `1` = one after another.
6. **Interrupted runs and sleep**
   - `run`, `approve`, `reject`, `sweep`: when foreman takes the run lock, every `in_progress` entry belongs to a process that is gone; it becomes `interrupted` with a hint (`run --pr X --revise` or `reject X`). `interrupted` counts as in flight.
   - `status` shows `interrupted` for an `in_progress` entry when no foreman process holds the lock.
   - `run` and `sweep` keep the Mac awake (`caffeinate -i -w <pid>`, stops with foreman). `FOREMAN_NO_CAFFEINATE=1` turns it off. Wrapping the command in `caffeinate -i` by hand is no longer needed.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `merge.docs_only_paths` | `["docs/*", "*.md"]` | a `main` move only in these paths is rebased at approve |
| `reviewer.max_revisions` | 2 | revisions before the owner decides |
| `reviewer.parallel_parts` | 3 | review parts at the same time |
| `baseline.allowed_failures` | `[]` | base failures that do not stop runs |
| env `FOREMAN_NO_CAFFEINATE` | unset | `1` = do not keep the Mac awake |

## Verification

- `tests/test_f09_approve_traps.py`: a failed approve leaves the branch at the checked commit; foreman's own docs commit does not block; a hand commit still blocks; a docs-only `main` move is rebased and merged; a code move needs `--revise`; `docs_only_paths` is configurable.
- `tests/test_f09_converging_revise.py`: section content and placement; the scope rule; an end-to-end revise with fake agents gets the previous concerns and the note and does not block on old code; the revision limit.
- `tests/test_f09_golden.py`: goldens inlined, other fixtures summarized; rewritten golden → hard override, new golden → none; `--update-golden` in a log is reported; the prompt forbids it.
- `tests/test_f09_green_base.py`: failing tests, crashes and timeouts on base are reported; allow list by gate and by pattern; read from `foreman.yaml`; a red base blocks the run before the implementer, an allowed failure does not; a flaky base failure is re-run and does not block.
- `tests/test_f09_parallel_and_interrupted.py`: parts reviewed concurrently (≤ `parallel_parts`) and merged in order with all tokens; `parallel_parts: 1` is sequential; stale `in_progress` → `interrupted`; the lock tells a live run from a dead one; the CLI marks interrupted runs; `caffeinate` only on macOS and not with `FOREMAN_NO_CAFFEINATE`.
