# F-08: complete review, and approve merges only what was checked

**Status:** implemented 2026-11-27 (owner + Claude, `Foreman-Manual`)
**Part of:** foreman improvements ([F-01 drift](./F-01-drift.md) · [F-04 cycles](./F-04-cycles.md) · F-08)

## Why

PR-35 (2026-11-26/27) showed two holes:

1. **The reviewer silently saw part of the code.** A file over `max_file_diff_chars` (15 000) was cut and the review still counted as complete: the first PR-35 review never saw the agent runner, rollback and case writing. After the file was split into a package the whole diff passed `max_diff_chars` (60 000) and was cut again. Each revise found new problems in code that had not been reviewed before (two complaints for one landing editing one directory concurrently was there from the first version).
2. **`approve` merged a branch changed after its checks.** A manual commit on the PR branch was merged without gates or review: approve only checked that `main` had not moved.

## What changed

- **Review in parts** (`agents.review_chunks`). If the diff fits, nothing changes. Otherwise a file larger than `max_file_diff_chars` is split into pieces at hunk boundaries (each piece repeats the file header and says `[part k/n of this file]`), pieces are packed into parts that fit `max_diff_chars` together with a header (`REVIEW PART i OF n`, the list of all files of the PR). Every reviewer (first and second) reviews every part; verdicts are merged, any rejection wins. Nothing is cut: a review is incomplete only when more than `reviewer.max_review_parts` (default 6) parts would be needed, and then it says so (+2, never auto-merged, second reviewer).
- **`checked_sha`.** After gates + review foreman records the commit it checked. `approve` refuses when the branch tip differs and points to `--recheck`.
- **`run --pr X --recheck`.** Gates + review on the existing branch, no implementer (after a manual commit). Fails if the gates fail.
- PRs checked before F-08 have no `checked_sha`: approve works for them as before.

## Cost

A diff of N parts costs N reviewer calls per reviewer. A PR that needs several parts is too big anyway (the roadmap rule is ~500 changed lines of code per PR); the parts make a big PR safe, not cheap.

## Verification

`tests/test_f08_complete_review.py`: every line of a large diff appears in exactly the parts sent to the reviewer and each part fits the prompt without truncation; too many parts → incomplete; one rejecting part rejects the PR; approve refuses a branch changed after its checks; recheck runs gates and review without the implementer and fails on failing gates.
