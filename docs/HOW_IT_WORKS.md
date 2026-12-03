# foreman: How It Works

**foreman** delivers roadmap PRs with coding agents: it hands a PR to an implementer agent, checks the result with its own gates and an independent reviewer, scores the risk and decides who merges. This document explains the principles: who does what, how a change travels from the backlog to `main`, and when a human must approve.

foreman is an **engine** (this repository) that works on **projects**. Everything specific to a project lives in that project's repository:
- **how carefully** to deliver (gates, risk weights, paths, agents, docs): `foreman.yaml` in the project root
- **what** to deliver: the project's `docs/roadmap.yaml` + its spec markdown
- **what a correct result means there** (read into the reviewer prompt): the file named by `context_file` in `foreman.yaml`

foreman finds the project from `--repo PATH`, then `$FOREMAN_REPO`, then the nearest `foreman.yaml` from the current directory upwards. Run it from inside the project: `cd ~/automation && foreman status`.

Checks added after the move to a standalone tool:
- **F-10** [the PR's tests must prove the change](features/F-10-tests-prove-the-change.md): changed tests run on the
  base commit; tests that pass there without the change cost risk points.
- **F-11** [release watch](features/F-11-release-watch.md): `foreman drift` compares the release in production with
  the previous one using the project's own metrics.
- **F-12** [spec check and acceptance criteria](features/F-12-spec-check-and-acceptance.md): specs name the tests
  that prove each behaviour; `foreman spec check` (mechanical + critic agent) before any work; each criterion must be
  proven by a named test that fails on base.

Examples below come from the first project, `automation` (a landing-page pipeline); its frozen config is the test fixture in `tests/fixtures/automation/`.

---

## 1. The idea in one paragraph

An **orchestrator** (a plain Python CLI) takes the next roadmap PR whose dependencies are already merged and creates an isolated git worktree and branch for it. It then lets an **implementer agent** (`agy`) make the change, and runs **quality gates** (tests) itself. If the gates fail, it feeds the failures back to the agent, up to 3 attempts. It then commits, asks a separate **reviewer agent** for an independent opinion, and computes a **risk score**. The score decides who merges:
- 🟢 the bot merges automatically;
- 🟡 the bot merges after a waiting window unless you put it on hold;
- 🔴 only you can approve.

Then it moves on to the next PR. **Only one PR is in flight at a time.**

```mermaid
flowchart TD
  A["docs/roadmap.yaml: backlog with dependencies & scores"] --> B{"Next PR whose dependencies are merged?"}
  B -- none --> Z["Stop: done, or waiting for your approval"]
  B -- found --> C["git worktree + branch foreman/pr-xx from main"]
  C --> C2["Baseline: run gates on untouched main (cached per commit)"]
  C2 --> S["Spec refresh: spec vs current code + change notes of deps"]
  S -- obsolete --> X
  S --> D["Implementer agent (agy) edits code + tests + living docs"]
  D --> E["Gates: tests, compile; compare with baseline"]
  E -- "new failures" --> F{"attempt < 3?"}
  F -- yes --> D
  F -- no --> X["Stop: mark failed, keep worktree, notify"]
  E -- pass --> G["Forbidden-path check, commit with Foreman-PR trailer"]
  G --> H["Reviewer agent (different model, read-only)"]
  H --> J["Risk score = static (roadmap) + dynamic (diff, review)"]
  J --> K{"Tier"}
  K -- "🟢 green" --> L["Auto-merge"]
  K -- "🟡 yellow" --> M["Merge after window unless 'hold'"]
  K -- "🔴 red" --> N["Wait for your approval"]
  L --> B
  M --> B
  N --> B
```

---

## 2. Roles

| Role | Who | Can do | Cannot do |
|---|---|---|---|
| **Orchestrator** | foreman, `foreman` (deterministic Python) | create branches/worktrees, run gates, commit, score, open PRs, merge 🟢/🟡 | decide anything "creative"; edit code |
| **Spec refresher** | `agy`, cheap model, no tools (`spec_refresh:` in `foreman.yaml`) | compare the spec with the current code before work starts; return `current` / `updated` / `obsolete` | change the scope or the **Verification** criteria (enforced), edit the roadmap file |
| **Implementer** | `agy` in the PR worktree | edit files inside the worktree | touch `main`, push, edit forbidden paths (enforced after the fact) |
| **Reviewer** | `agy` with a *different* model, `--mode plan` (read-only) | read the diff and the PR spec, return `{approve, concerns}` | edit anything |
| **CI** | GitHub Actions (`.github/workflows/ci.yml`) | re-run gates on GitHub for every PR | — |
| **You** | human | approve 🔴, hold 🟡, change policy, stop the bot | — |

The key principle is that **the agent never grades its own work**. The orchestrator runs the gates, a different model reviews, and the numeric policy decides.

---

## 3. Sources of truth

| What | Where | Why it is there |
|---|---|---|
| What each PR must do (human-readable spec) | [`TECH_DEBT_ROADMAP.md`](./TECH_DEBT_ROADMAP.md), section `## PR-XX:` | The implementer and the reviewer both receive this exact section |
| Metadata (dependencies, impact, effort, change type, soak time) | [`roadmap.yaml`](./roadmap.yaml) | Machine-readable; drives ordering and static risk |
| Risk weights, tiers, gates, sensitive/forbidden paths, agent settings | [`foreman.yaml`](../foreman.yaml) | One place to tune how strict foreman is in this repo |
| **Which PRs are merged** | **git history of `main`**: commits carrying the trailer `Foreman-PR: PR-XX` (older commits: `Debt-PR`, still read) | Survives bot restarts and manual merges; there is no separate database that can drift |
| Status tables in `TECH_DEBT_ROADMAP.md` and `TECH_DEBT.md` | blocks between `<!-- foreman:status:… -->` markers, **generated** from the trailers and `roadmap.yaml` (section 13) | A view of git, never edited by hand, so it cannot drift |
| What each merged PR changed | `docs/changes/PR-XX.md`, written by foreman at merge time (section 13) | Context for humans and for later PRs, kept in git |
| **Changes made outside foreman** (hotfix, ops scripts, foreman itself) | the commit trailer `Foreman-Manual: <reason>`, written by you (foreman only reads it) | `foreman drift` reports code changes that carry no foreman trailer at all (section 18) |
| In-flight bookkeeping (attempts, branch, last score) | `.foreman/state.json` (git-ignored) | Convenience only; it can be deleted safely |
| Reports per PR | `.foreman/reports/PR-XX.md` (git-ignored) and the GitHub PR body | Audit trail |

> [!NOTE]
> If you merge a roadmap PR **by hand**, add the trailer `Foreman-PR: PR-XX` to the squash commit message and foreman will treat it as done. Then run `foreman docs` to refresh the status blocks.

---

## 4. Ordering rules

1. A PR is **ready** when every PR in its `depends_on` list is merged into `main`.
2. **Soak time:** two-step changes (`PR-01b`, `PR-09b`, `PR-13b`, which switch shadow mode → enforce) also require `soak_days` to have passed since their dependencies were **released** (the first `rel-*` tag containing them, `soak_from: release`; see [DEPLOY.md](./DEPLOY.md)). A local merge does not count, because shadow-mode logs only exist once the code runs in production.
3. Among ready PRs, the bot picks the highest **Impact ÷ Effort**, then the lowest PR number.
   **Cycles (section 19):** once `docs/cycles/` exists, only PRs of the approved cycle and `urgent: true` PRs are candidates.
4. **One in flight:** `run --next` refuses to start while another PR is in progress or awaiting merge. PRs are sequential by nature: most of them depend on earlier ones and touch the same files.

---

## 5. Quality gates

Gates are defined in `foreman.yaml` and run by the orchestrator (not the agent) inside the PR worktree:

| Gate | Command (initial) | Purpose |
|---|---|---|
| `compile` | `python -m compileall -q app tools` | Syntax errors anywhere |
| `foreman-tests` | `pytest tests` | foreman's own tests |
| `unit-tests` | `pytest -m 'not db'` (since PR-00; before it: `--noconftest` workaround) | Application unit tests without PostgreSQL |
| `lint` | `uvx ruff@0.15.12 check --select F,E9,B,ASYNC …` (JSON output) | Undefined names, unused/redefined code, bugbear, blocking calls in async code. Only **new** violations count; line numbers are ignored so moved code is not "new" |

**Baseline comparison.** The current test suite is **not** fully green on `main`. Some tests fail for environmental or stale reasons, which is exactly what PR-00 fixes. So the rule is **"no *new* failures"**:
- Before the agent starts, the gates run once on the untouched base commit (cached per commit SHA **and** gate definitions, so changing a gate command re-runs the baseline).
- After the agent finishes, a PR passes when every test that fails on the branch was already failing on the base commit.
- **The base must be green (F-09).** A failure on the base commit stops the run before the implementer starts, because "no new failures" cannot see it. Known failures go to `baseline.allowed_failures` in `foreman.yaml` (`gate` or `gate::test-id pattern`); `--force` runs anyway. See [F-09](./foreman/F-09-converging-runs.md).

PR-00 makes the suite runnable without PostgreSQL. At that point, the `unit-tests` gate switches to `pytest -m "not db"`, and the landing regression checklist (RC) from the roadmap can be added as an extra gate.

**Git-ignored files.** After the gates, the bot lists untracked files hidden by `.gitignore` in the worktree (caches and virtualenvs excluded). Any such file is a failing check that is fed back to the implementer: the commit would silently miss it, so the tests pass locally and fail on a clean checkout. PR-17 hit exactly this: `.gitignore`'s `ticket_*/` swallowed `tests/fixtures/landings/vsl/ticket_assets/`. `.gitignore` itself is a human-only path.

**PR-specific verification (`verify:` in `roadmap.yaml`).** The generic gates can miss the actual point of a PR. In the PR-00 pilot, the `unit-tests` gate ran with `--noconftest`, so it bypassed the very `conftest.py` the PR was rewriting. So each PR can list its own commands, and they **must exit 0** (no baseline comparison).
- Example for PR-00: `pytest -m 'not db' --collect-only` must collect without errors, and every new script must answer `--help`.
- These commands live in `roadmap.yaml`, which the agent may not edit, so it cannot relax its own acceptance criteria.

---

## 6. Risk model: who approves

### 6.1 Static part (from `roadmap.yaml`)
| `change_type` | Points | Meaning |
|---|---|---|
| `tests_only`, `docs` | 0 | No production code changes |
| `safe` | 1 | Behaviour-preserving fix |
| `flag`, `shadow` | 2 | New behaviour introduced behind a flag or logged only |
| `architecture` | 3 | Refactor that golden tests must prove identical |
| `enforce`, `breaking_config` | 5 | Switches behaviour on, or requires new configuration |
| Impact ≥ 4 | +1 | High blast radius if wrong |

### 6.2 Dynamic part (from the actual diff and review)
| Signal | Points |
|---|---|
| Changes in **sensitive paths** (`scraper.py`, `landing_finalizer.py`, `script_sanitizer.py`, `core/config.py`, `workers/`, `Dockerfile`, …) | +2 |
| Every 300 **weighted** changed lines. Lines in `tests/` and `scripts/` count at ×0.25, because new standalone tests should not be punished | +1 |
| No test files changed or added | +2 |
| Reviewer **rejected**, reported a **blocker/major** concern, or was **unavailable** (no independent review = treated as a concern) | +2 |
| Reviewer approved with only **minor** concerns | 0 (`reviewer_minor`) |
| Review **incomplete**: diff truncated, or the second reviewer was unavailable (also never auto-merged) | +2 |
| Reviewer reported a **blocker** | always 🔴 |
| Needed ≥ 2 implementer attempts | +1 |
| An **existing** golden expectation was rewritten (`golden_paths`, lines deleted). New goldens added by PR-17 do not count | +3 and a hard override (always 🔴, F-09) |

### 6.3 Tiers
| Score | Tier | What happens |
|---|---|---|
| **≤ 2** | 🟢 **green** | Merged automatically after the gates (and CI, in GitHub mode) are green |
| **3–4** | 🟡 **yellow** | Merged automatically after the **merge window** (24 h) unless you add the `hold` label, or approve earlier with one click |
| **≥ 5** | 🔴 **red** | Waits for your explicit approval |

### 6.4 Hard overrides (always 🔴, or the PR is blocked)
- The implementer touched a **forbidden path** (`.github/`, `docs/roadmap.yaml`, **all of `foreman/`** and `foreman.yaml` (the engine and its config), `docs/changes/` (written by foreman), `.pre-commit-config.yaml`, `.env*`, `storage/`): the PR is **blocked** and not even proposed. An agent must never be able to change its own judge.
- The implementer touched a **human-only path** (`human_paths`: any `conftest.py`, `pyproject.toml`, `uv.lock`, `Dockerfile`, `docker-compose.yml`). These are allowed when the spec needs them, but they change how tests run or what gets installed, so the PR is always 🔴.
- The **test suite may have been weakened**: tests or assertions removed, `skip`/`xfail` added, collection disabled, or fewer/more-skipped tests than on the base commit. These are always 🔴, never a gate failure, because some PRs (PR-28) legitimately remove a stale test. The findings are listed in the report and given to the reviewer.
- The reviewer reported a **blocker**.
- A **possible secret or personal data** was added: private keys, AWS/GitHub/Slack/Google/OpenAI/Anthropic/Telegram tokens, JWTs, `key/token/password = "<long literal>"` (placeholders such as `REDACTED` are ignored), and real-looking e-mail addresses in fixture/data paths.
- All overrides that apply are listed in the report, even when an earlier one already made the PR red.
- The PR is marked `manual_only: true` in the roadmap (secrets, Docker, enforce switches, parallelism).
- The diff exceeds the hard limit (`max_changed_lines`, counted on weighted lines).

---

## 7. Two operating modes

### Local mode (default, pilot)
No GitHub interaction. Everything happens on your Mac.
- 🟢 PRs are squash-merged into local `main` automatically **only if** `local_auto_merge: true` in `foreman.yaml` or `--auto-approve` is given. It is **false** during the pilot.
- A PR that touches a **sensitive path** is auto-merged only with `merge.auto_merge_sensitive: true` (set since 2026-11-25, [decision 0010](./decisions/0010-auto-merge-yellow.md)); it always gets the second reviewer, and both must approve. Red PRs always wait for you.
- **One foreman process per repository:** `run`, `approve`, `reject` and `sweep` take a lock (`.foreman/run.lock`); a second one exits with "another foreman process is running".
- `approve` refuses when `main` has moved since the PR's gates ran, because the combination was never tested. `run --pr PR-XX --revise` rebases and re-runs everything.
- Otherwise the branch waits for you. Review it with `git diff main...foreman/pr-xx-…`, then:
  ```bash
  foreman approve PR-05   # squash-merge into local main
  foreman reject PR-05    # drop the branch and worktree
  ```
- Nothing is pushed. You push `main` yourself when you are happy.

### GitHub mode (`run --push`)
Requires the GitHub CLI (`brew install gh && gh auth login`) and the CI workflow on `main`.
- The bot pushes the branch and opens a PR with the report as its body and a `risk:green` / `risk:yellow` / `risk:red` label.
- 🟢 the bot enables auto-merge (`gh pr merge --auto --squash`), so GitHub merges once CI is green.
- 🟡 `foreman sweep` (run it manually or on a schedule) merges yellow PRs that:
  - are older than the window;
  - have green checks;
  - have no `hold` label.
- 🔴 the PR waits for your review on GitHub.
- Recommended repository settings:
  - branch protection on `main` that requires the CI check;
  - `CODEOWNERS` for `.github/`, `docs/roadmap.yaml`, `foreman/`, `foreman.yaml`.

---

## 8. Safety rails

- **Isolation.** Every PR is developed in `.foreman/worktrees/PR-XX` on its own branch. Your working copy and `main` are never edited by the agent.
- **No pushes by default.** Pushing happens only with `--push`.
- **Time limits** on every agent call and every gate (configured in `foreman.yaml`). Processes that hit the limit are killed together with their children.
- **Attempts limit:** 3 implementer attempts per run. On the 4th failure the bot stops, keeps the worktree for inspection and records the reason.
- **Agent sandbox:** the implementer runs with `--sandbox` (terminal restrictions) by default.
- **Forbidden paths** are verified from the diff after the agent finishes, so the agent cannot quietly relax the rules it is judged by.
- **Kill switch:** `Ctrl+C` stops the bot. Running `foreman reject PR-XX` cleans up.

---

## 9. Commands

```bash
foreman status          # all PRs: merged / ready / blocked, where (released / deployed), static risk
foreman next            # which PR would run next, and why
foreman show PR-05      # spec section + metadata + static risk
foreman run --pr PR-05  # run one PR (local mode)
foreman run --next      # run the next ready PR
foreman run --next --max 5   # keep going while PRs auto-merge
foreman run --pr PR-05 --dry-run  # plan only, no agent, no commits
foreman run --pr PR-05 --revise --note "…"  # improve the existing branch
foreman run --pr PR-05 --no-refresh  # skip the spec refresh: use the spec exactly as written
foreman run --pr PR-05 --recheck    # gates + review on the branch, no implementer (after a manual commit)
foreman approve PR-05   # local mode: squash-merge into main
foreman reject PR-05    # local mode: drop branch + worktree
foreman sweep           # GitHub mode: merge yellow PRs past the window
foreman check-reviewer  # reviewer model(s) vs a canary PR with a planted bug
foreman stats           # calibration: bot tier vs your decisions, reviewer approval rate, cost
foreman docs            # regenerate the status blocks in docs/ (--check: exit 1 if stale, used by CI)
foreman drift           # read-only: desired vs actual state (--json for agents, --all for details)
foreman cycle status    # the improvement cycle: goals, PRs, deadline (new / analyze / approve / amend / close)
```

---

## 10. Revising a PR instead of starting over

When a PR is close but not right, `run --pr PR-XX --revise [--note "…"]` keeps the agent's work and asks it to fix it:
1. The existing branch is rebased onto the current `main`.
2. The bot runs all checks on it (the "pre-check").
3. The implementer receives:
   - the spec;
   - a **REVISION** notice;
   - your `--note`, which has the highest priority;
   - the reviewer's previous concerns;
   - the failing checks.
4. From there, the normal loop runs: gates → commit → review → score.

This is cheaper than `reject` + `run`, because the agent does not rewrite everything from scratch.

## 11. How the reviewer works

The reviewer is the only independent opinion on the code itself, so it is built not to rubber-stamp.

- **Input.** The spec, the full diff, a summary of the checks that passed, and **code context**: the post-change source of every changed production function, plus up to 5 call sites of each in other files (names defined in several files are skipped). Tests are not repeated in the context because they are already in the diff. The budget is `max_context_chars`.
- **Prompt-injection guard.** Spec, diff and context are wrapped in BEGIN/END markers and declared as data. Instructions found inside them are to be reported, not followed.
- **Structured verdict.** The JSON schema requires a checklist (`spec_fulfilled`, `behaviour_preserved`, `tests_prove_change`, `no_tests_weakened`, `no_bugs`, `production_output_safe`, `docs_updated`; a failed `docs_updated` is only a minor concern, see 13.1), each with `ok` and one sentence of `evidence`, and concerns with a `severity` of `blocker`, `major` or `minor`.
- **Consistency is enforced by the orchestrator, not trusted:**
  - `approve` is forced to false when there is a blocker/major concern or a failed checklist item;
  - a rejection without a stated concern becomes a major concern;
  - missing evidence becomes a minor concern;
  - plain-string concerns from older outputs count as major.
- **Diff shaping.** Files matching `summarize_paths` (fixtures, minified assets, lock files) are listed with their size instead of being inlined, and a single file's diff is capped at `max_file_diff_chars`, so the budget goes to code. In PR-17 this cuts the diff from 61k to 18k characters. Fixture contents are left to the human and to the secret scan.
- **Truncation.** If the diff exceeds `max_diff_chars`, the reviewer is told so explicitly and the review is marked **incomplete** (+2, never auto-merged).
- **Second opinion** (`second_model`, `second_when`). A stronger model reviews the same input when a sensitive path is touched, the static risk is already red, the first review was incomplete or unavailable, or the first reviewer contradicted itself. The verdicts are merged: **any "no" wins**, and concerns are combined. If a requested reviewer is unavailable, the review is incomplete.
- **Self-check.** `check-reviewer` sends both reviewer models a canary PR with a planted bug (an unbound variable and a vacuous test). It passes only if `agy` accepts the schema, the full checklist comes back with evidence, and the bug is rejected as blocker/major. Run it after changing a model, the prompt or agy itself. Raw output goes to `.foreman/reports/reviewer-check/`.
- **Report.** Each concern is listed with its severity, file, evidence and the reviewer that raised it, followed by the checklist.

### 11.1 Large diffs are reviewed in parts (F-08)

A diff larger than `reviewer.max_diff_chars` is not truncated: it is cut into parts (huge files into pieces at hunk boundaries), every reviewer reviews every part in full, any rejection wins. The review is incomplete only beyond `reviewer.max_review_parts` parts. `approve` merges only the commit that was checked: after a manual commit on the branch run `run --pr X --recheck`. Details: [F-08](./foreman/F-08-complete-review.md). Since F-09 up to `reviewer.parallel_parts` (default 3) parts are reviewed at the same time, and golden expectations (`golden_paths`) are always inlined, never summarized.

### 11.1a Revisions converge; approve does not trap (F-09)

- A revision is reviewed with the owner's notes, the previous blocker/major concerns and the list of files it changed. A new major in a file the revision did not change becomes minor; a concern still there is `NOT FIXED`. After `reviewer.max_revisions` (default 2) revisions foreman asks the owner to approve, split or reject.
- `approve` checks everything before it writes; a failed merge leaves the branch at the checked commit; foreman's own docs commit never blocks a retry; a `main` move only in `docs/` or `*.md` is rebased instead of needing `--revise`.
- An interrupted run shows as `interrupted`; `run` keeps the Mac awake by itself (`caffeinate -i`).
Details: [F-09](./foreman/F-09-converging-runs.md).

### 11.2 `--auto-approve reviewed` (decision 0014)

Merges a PR of any tier when the review is complete, every reviewer approved without blocker/major, a red PR had two reviewers, and no hard override applies (secrets, weakened tests, human-only paths incl. `package.json`, `enforce`/`breaking_config`, `manual_only`, oversized diff). Hard overrides are listed in the report as `override: … -> red` and always wait for the owner. Details: [0014](./decisions/0014-auto-merge-reviewed.md).

## 12. Token accounting

Both agents run with `agy --output-format json`. That output includes a `usage` block (input, output, thinking and cache-read tokens). The bot sums it per role and writes it to the report (`## Tokens`) and to `state.json`. Pilot reference point: one PR-00 review cost about 30k tokens.

## 13. Generated documentation

Documents must not drift from the code, and agents must not edit their own specs. So the documentation is split by **who writes it and when**:

| Layer | Files | Written by | When |
|---|---|---|---|
| Audit (dated input) | `TECH_DEBT.md` | nobody: frozen, line links pinned to the audited commit | never (except its generated status block) |
| Specs (intent) | `TECH_DEBT_ROADMAP.md` `## PR-XX:` sections | a human | before a PR starts |
| Living description | `ARCHITECTURE.md`, `README`, `DEPLOY.md`, `.env.sample` (`docs.living`) | the implementer, in the same PR, enforced by `docs.rules` + the reviewer's `docs_updated` item | with the code |
| Status and change log | status blocks, `docs/changes/PR-XX.md` | **foreman, deterministically** | at merge time |

**Status blocks.** Text between `<!-- foreman:status:<block>:begin -->` and `…:end -->` is generated (`foreman/docs_status.py`; files and blocks are listed under `docs:` in `foreman.yaml`). `prs` gives one row per roadmap PR (merged, shadow state, ready, waiting, soak); `issues` gives one row per audit item. Whether a merged fix is actually active is never guessed from `change_type` (a `flag` PR may ship its behaviour on): a PR whose new behaviour stays off after the merge declares it in `roadmap.yaml` as `dormant: "FLAG=default"`, and the docs then say "off by default". Shadow PRs are recognised by their enforce follow-up (PR-xxb). The status is a pure function of **which PRs are merged** (the PR trailers) plus `roadmap.yaml`: no hashes, tags or dates. That is what makes it exact before the merge:

1. When a PR is merged (`approve`, local auto-merge) or pushed (`--push`), foreman adds one commit to the PR branch: the regenerated status blocks, computed from the branch, which already carries this PR's trailer, plus `docs/changes/PR-XX.md`. It is marked with the `Foreman-Docs: PR-XX` trailer.
2. The squash merge folds it into the PR's commit, so `main` is always consistent. `run --revise` drops that commit first and it is rewritten at merge time, so the forbidden-path check never sees it.
3. CI runs `foreman docs --check` (with full git history) and fails if a block is stale, for example after a manual merge. The fix is `foreman docs`.
4. A broken docs setup (missing markers) never blocks a merge: foreman logs a warning, merges, and CI points at the drift.

Live data (release tags, soak dates, in-flight PRs) stays in `foreman status`.

**Change notes** (`docs/changes/PR-XX.md`): closes / type / risk / who approved, the reviewer's summary, the implementer's own notes, new and changed files, and the review notes that were accepted at merge (candidates for follow-ups). They are never edited; a correction is a new note.

### 13.1 Living docs, enforced

The implementer is told which files are living docs (`docs.living`: `ARCHITECTURE.md`, `DEPLOY.md`, `README.md`, `.env.sample`) and must keep them true in the same PR. They are exempt from `forbidden_paths`, which is why `.env.sample` is editable although `.env.*` is forbidden (`.env` itself stays forbidden, and the secret scan still runs on the diff).

Two independent checks:
- **Rules** (`docs.rules`, `foreman/docs_rules.py`): mechanical, run with the gates after every implementer attempt. A rule fires when a matching file changes (optionally: only new files, or only when an added line matches a regex) and none of the required files changed. A violation is a failing check, so the agent gets it as feedback and fixes the docs in the loop, like a failing test. Rules in this repo: `new-setting` (a settings field in `config.py` → `.env.sample`), `new-env-read` (`os.environ.get("X")` → `.env.sample`), `new-module` (new file in `app/` → `ARCHITECTURE.md`), `new-script` (new file in `scripts/` → an entry-point doc). A PR can opt out with `docs_exempt: [rule]` in `roadmap.yaml`.
- **Reviewer** checklist item `docs_updated`: the semantic part (a changed behaviour that the docs still describe the old way). A failure is a **minor** concern: it is listed in the report and the change note, and does not block approval.

## 14. Spec refresh: the spec against the current code

Specs are written up front; by the time a PR runs, earlier PRs have moved, renamed and changed the code they talk about. Before the implementer starts, a separate cheap model (`spec_refresh:` in `foreman.yaml`, no tools) receives the spec, the **current source** of every file and symbol it references (`foreman/spec_refresh.py` resolves links, file names, `Class.method` names, class fields and module names) with a list of names that appear nowhere in the code any more, and the change notes of the PRs it depends on (`docs/changes/<dep>.md`). It answers:

| Answer | What foreman does |
|---|---|
| `current` | uses the spec as written |
| `updated` | gives the rewritten spec to the implementer **and** the reviewer, with a note of what changed; saves it to `.foreman/reports/PR-XX-spec.md`, the report and later the change note. The roadmap file is not edited |
| `obsolete` | stops before the implementer and removes the empty branch. You fix the spec, or run with `--no-refresh` / `--force` |
| (no answer) | uses the spec as written; logged |

Guard rails enforced by foreman: the heading and every **Verification** section must be unchanged (acceptance criteria are not the refresher's to change), the spec may not more than double, and no line-number links. A refresh that breaks one of them is discarded (`rejected`) and the original spec is used. `--revise` reuses the previous refresh while the roadmap section is unchanged.

## 18. Drift: desired vs actual state

foreman derives what is merged from git (section 3). `foreman drift` does the same for the rest of the real state and lists where it differs from what it should be, the way `terraform plan` does for infrastructure. It only reads: read-only git commands and file reads, and of the production `.env` only key names plus the values of the flags listed in `drift.expect_env`. Spec and rationale: [F-01-drift.md](./foreman/F-01-drift.md).

| Area | Compares |
|---|---|
| `prod` | the production checkout (`drift.prod_path`) with the release tags: untagged or edited production, a release not deployed, merged PRs waiting too long, how far `main` is ahead |
| `manual` | commits after `drift.manual_since` that change `drift.code_paths` without a `Foreman-PR`, `Foreman-Docs` or `Foreman-Manual` trailer |
| `env` | production `.env` keys with `drift.env_docs` (undocumented settings), expected values (`drift.expect_env`), settings left at their defaults |
| `flags` | merged PRs whose behaviour stays off (`dormant`), soak timers of enforce follow-ups, follow-ups ready for you |
| `docs` | generated status blocks (same as `foreman docs --check`), docs nobody links to |
| `workspace` | `state.json` entries stuck in flight, worktrees without a PR, git lock files |

Severity: 🔴 the project state is misrepresented (e.g. production differs from every release, stale status blocks), 🟡 a change without a trace or something waiting for you, ℹ️ a reminder. The command exits 1 when an unaccepted 🔴 remains, so it can run on a schedule.

**Accepting a finding.** Some differences are deliberate. List them under `drift.accepted` in `foreman.yaml` with the finding id (shown by `--json`; fnmatch patterns allowed), a required `reason` and an optional `until` date after which the finding returns. An entry that no longer matches anything is reported, so the list does not rot.

**After a deploy** run `foreman drift` once: it confirms that production is on the tag you meant and that nothing was edited there.

---

## 19. Improvement cycles

The roadmap is no longer one endless list. Work runs in cycles: analysis → plan (1-3 measurable goals, 5-8 roadmap PRs) → one approval by you → foreman as described above → retro. A cycle closes when every PR is **deployed** or after 14 days, whichever comes first; unfinished PRs go back to the pool. An approved plan changes only through `cycle amend` with a reason; `urgent: true` in `roadmap.yaml` is the interrupt lane. Ideas go to [inbox.md](./inbox.md), decisions to [decisions/](./decisions/README.md). Spec: [F-04-cycles.md](./foreman/F-04-cycles.md); first cycle: [2026-11-C1](./cycles/2026-11-C1/plan.md).

