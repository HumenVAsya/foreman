# F-01: `foreman drift` — desired state vs actual state

**Status:** approved 2026-11-25, implemented (see [AUTOMATION.md](../AUTOMATION.md), section 18)
**Part of:** foreman improvements F-01…F-04 (F-02 production metrics, F-03 Telegram, F-04 cycles / decisions / inbox)

## Why

foreman already derives *what is merged* from git instead of a hand-kept list (section 3 of [AUTOMATION.md](../AUTOMATION.md)). Everything else about the real state of the project is still checked by hand. On 2026-11-24 it took a long manual investigation to find out which merged PRs were running in production, which commits bypassed foreman, which settings production uses, and which plans live outside the roadmap. Several findings were already stale an hour later (production was deployed in the meantime).

The model is Terraform: a **desired state** (roadmap, release tags, config documentation, accepted exceptions), an **actual state** collected from its sources (git, release tags, the production checkout, its `.env`, `.foreman/state.json`), and a **plan** that shows the difference. `foreman drift` is that diff. It only reads and never fixes.

## Scope

1. `foreman drift`: a read-only command that lists differences between the desired and the actual state.
2. A trace for every manual change: the `Foreman-Manual:` commit trailer and a `drift.accepted` list in `foreman.yaml`.
3. `foreman status` shows where each PR is: merged, released, deployed, soak.

**Not in F-01:** fixing anything automatically; reading secret values; production logs and metrics (F-02, after PR-23 makes logs machine-readable); notifications (F-03); cycles (F-04). The generated status blocks in `docs/` stay a pure function of the PR trailers (section 13): live data stays in CLI output.

## 1. Command

```
foreman drift            # human-readable, grouped by area
foreman drift --json     # the same findings for agents (F-04: cycle analyze)
foreman drift --all      # also show accepted findings and full info lists
```

Exit code: `1` if there is at least one unaccepted 🔴 finding, otherwise `0` (for a scheduled run or CI).

**Code:** `foreman/drift.py` with

```python
@dataclass(frozen=True)
class Finding:
    id: str          # stable, e.g. "manual:e7480ee", "env-undocumented:FOO"; used by drift.accepted
    severity: str    # "red" | "warn" | "info"
    area: str        # prod | manual | env | flags | docs | workspace
    title: str
    detail: str = ""
    action: str = ""  # what to do about it
```

and one function per check, `check_x(ctx) -> list[Finding]`. A check that raises becomes a single `info` finding ("check X failed: …"); the other checks still run.

**Read-only by construction:** only read-only git commands (`log`, `rev-parse`, `merge-base --is-ancestor`, `for-each-ref`, `tag --points-at`, `status --porcelain`) and file reads. A test runs `drift` on fixture repositories and asserts that nothing changed in either of them.

## 2. Checks (v1)

### prod: production checkout vs releases
Source: `drift.prod_path` (git checkout of the production queue, see [DEPLOY.md](../DEPLOY.md)).

| Rule | Severity | Id |
|---|---|---|
| Production path missing or not a git checkout: production checks are skipped | info | `prod:unreachable` |
| Production `HEAD` is not exactly on a release tag | 🔴 | `prod:untagged` |
| Tracked files changed in production (`git status --porcelain -uno`) | 🔴 | `prod:dirty` |
| A newer release tag exists than the deployed one | warn | `prod:not-deployed:<tag>` |
| A merged roadmap PR is not in production `HEAD` for more than `drift.undeployed_days` | warn | `prod:waiting:<PR>` |
| Commits on `main` not in production that touch `drift.code_paths` (count + list with `--all`) | info | `prod:behind` |

### manual: changes that bypassed foreman
Commits on `main` after `drift.manual_since` that touch `drift.code_paths` and carry none of `Foreman-PR`, `Foreman-Docs`, `Foreman-Manual` (or legacy `Debt-PR`) → **warn**, id `manual:<sha>`, with the subject line.

### env: production configuration
Production `.env` is parsed for **key names only**. A value is read only for keys listed in `drift.expect_env` (non-secret flags).

| Rule | Severity | Id |
|---|---|---|
| Key set in production but documented in none of `drift.env_docs` | warn | `env-undocumented:<KEY>` |
| Key in `drift.expect_env` whose production value differs (shows expected and actual) | 🔴 | `env-value:<KEY>` |
| Keys documented in `.env.sample` but not set in production (defaults apply): one line with the count | info | `env-defaults` |

### flags: switched-off behaviour and soak
From `roadmap.yaml` (`dormant`, `soak_days`, enforce follow-ups) and the release dates foreman already computes.

| Rule | Severity | Id |
|---|---|---|
| Merged PR with `dormant:` (behaviour stays off) | info | `flag:dormant:<PR>` |
| Follow-up whose only blocker is soak: days left | info | `soak:waiting:<PR>` |
| Follow-up that is ready (soak passed) and `manual_only` | warn | `soak:ready:<PR>` |

### docs: documentation vs git
| Rule | Severity | Id |
|---|---|---|
| Generated status blocks out of date (`docs_status.sync(check=True)`, same as `foreman docs --check`) | 🔴 | `docs:stale` |
| Markdown file in `docs/` that no other doc, README, `foreman.yaml` or `roadmap.yaml` links to | info | `docs-orphan:<path>` |

### workspace: foreman's own bookkeeping
| Rule | Severity | Id |
|---|---|---|
| `state.json` entry in flight for a PR that is merged, or untouched for more than 7 days | warn | `ws:stale-state:<PR>` |
| Directory in `.foreman/worktrees/` with no in-flight state | info | `ws:orphan-worktree:<PR>` |
| `*.lock` files under `.git/` (git commands fail while they exist) | warn | `ws:git-lock` |

## 3. Configuration (`foreman.yaml`)

```yaml
drift:
  prod_path: ../automation-prod      # relative to the repo root; missing → prod checks are skipped
  code_paths: [app/, scripts/, run_ticket.py, run_queue.sh, Dockerfile, pyproject.toml, uv.lock, alembic/]
  manual_since: "5999239"            # last commit before F-01; older commits are history (see below)
  env_docs: [.env.sample, docs/DEPLOY.md]
  expect_env:                        # the only values drift reads; never list secrets here
    DEPLOY_ROLE: production
  undeployed_days: 3
  accepted:                          # findings you decided to live with; the reason is required
    - id: docs-orphan:docs/NEXT_QA_PANEL.md
      reason: QA panel plan; moves into docs/cycles/ with F-04
      # until: 2026-12-15             # optional: show it again after this date
      # (removed 2026-11-25: decision 0002 links the file, drift reported the entry as unused)
```

**History before F-01.** Eight commits since the audit snapshot changed code without a foreman trailer (ops work, foreman itself, one landing fix: `69dad2b`, `e9848ff`, `3727612`, `105b07a`, `5507efd`, `9abd710`, `e7480ee`, `0ade0da`). They are known and described in the docs, so `manual_since` starts after them instead of 8 accepted entries. It is quoted in YAML: an unquoted sha such as `1234e56` would be read as a number.

**Open decision:** production runs with `APP_ENV=development`, which makes logs Rich-formatted (unparseable). It is not put into `expect_env` until decided (PR-23 / logging).

## 4. `Foreman-Manual` trailer

A manual commit (hotfix in production, ops script, foreman itself) adds one line to its message:

```
Foreman-Manual: hotfix, queue matched agent processes (see DEPLOY.md)
```

foreman never writes this trailer; it only reads it. Manual merges of roadmap PRs keep using `Foreman-PR` as before. AUTOMATION.md section 3 gets a row for it.

## 5. `foreman status`: where each PR is

A new column `prod` per PR: `—` (not merged) → `merged` → `released rel-X` → `deployed`, plus the soak state for enforce follow-ups. "Deployed" means the merge commit is an ancestor of production `HEAD` (`drift.prod_path`); without a reachable production checkout the column stops at `released`.

## 6. What it would show today (state at 2026-11-25 00:45)

```
foreman drift   main 5999239 · prod rel-2026-11-23-3 (62dd243)

prod
  ℹ️ main is 1 commit ahead of production; it touches no code paths (foreman + docs only)
env
  ℹ️ 16 settings from .env.sample are not set in production: defaults apply (--all lists them)
flags
  ℹ️ PR-10 merged with TICKET_RETRY_ENABLED=false; no roadmap PR switches it on
  ℹ️ PR-01b, PR-09b: soak ends 2026-11-30 (released in rel-2026-11-23-1)
docs
  ✓ status blocks up to date
  (accepted) docs/NEXT_QA_PANEL.md is not linked from anywhere

0 🔴 · 0 warn · 3 info · 1 accepted
```

## 7. Tests (`tests/test_drift.py`)

Fixture: a temporary dev repository with trailers and release tags, and a clone of it as "production".
- one test per rule (positive and negative);
- read-only: trees, refs and `.env` of both repositories are byte-identical after `drift`;
- secrets: a production `.env` with `SECRET_TOKEN=abc123` → neither the text nor the JSON output contains `abc123`;
- `accepted` hides a finding, `until` in the past shows it again, an entry without `reason` is a config error;
- exit code 1 only for unaccepted 🔴.

## 8. Docs updated in the same change
- AUTOMATION.md: section "Drift" (what is compared, severities, accepting findings) and the `Foreman-Manual` row in section 3.
- DEPLOY.md: run `foreman drift` after a deploy.

## 9. Delivery

foreman's own code is not part of the roadmap, so F-01 is implemented directly (like earlier foreman changes), with the gates `compile`, `foreman-tests` and `lint`, and its commit carries `Foreman-Manual: F-01 foreman drift`.
