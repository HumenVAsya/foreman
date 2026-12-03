# foreman

foreman delivers roadmap PRs with coding agents. For each PR it refreshes the spec against the code, lets an implementer
agent work in a git worktree, runs the project's own gates, gets an independent review, scores the risk and either
merges or waits for the owner. How it works: [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md). Feature specs: [docs/features/](docs/features/).

## Install

```bash
uv tool install --editable ~/foreman     # development: changes in ~/foreman apply at once
# or a fixed version:
uv tool install git+ssh://git@github.com/HumenVAsya/foreman.git@v0.1.0
```

Requirements on the machine that runs it: `git`, `uv`, the `agy` CLI (implementer/reviewer agents), optionally `gh` (GitHub mode).

## Use it in a project

A project is any git repository with a `foreman.yaml` in its root (see `tests/fixtures/automation/foreman.yaml` for a
complete example). Run foreman from inside the project:

```bash
cd ~/automation
foreman status          # all PRs: merged / ready / blocked
foreman run --next      # deliver the next ready PR
foreman approve PR-05   # merge a PR that waits for you
foreman drift           # desired vs actual state
foreman spec check PR-05   # is the spec ready? sections, acceptance criteria, critic
```

foreman finds the project from `--repo PATH`, then `$FOREMAN_REPO`, then the nearest `foreman.yaml` upwards from the
current directory. It refuses to run in a production checkout (`.prod` marker or `DEPLOY_ROLE=production` in `.env`).

What lives where:

| | where |
|---|---|
| engine: orchestrator, gates runner, risk model, prompts, tests | this repository |
| how carefully to deliver: gates, risk weights, paths, agent models | `foreman.yaml` in the project |
| what to deliver: roadmap + specs | `docs/roadmap.yaml` + spec markdown in the project |
| what a correct result means in the project (reviewer context) | `context_file` in `foreman.yaml` |
| in-flight state, worktrees, reports | `work_dir` (default `.foreman/` in the project, git-ignored) |
| optional: run changed tests on base (F-10) | `prove:` in `foreman.yaml` |
| optional: check specs before work, acceptance criteria (F-12) | `spec_check:` in `foreman.yaml` |
| optional: metrics per release for `drift` (F-11) | `drift.watch:` in `foreman.yaml` + a metrics command in the project |

The engine is outside the project, so a project's agents cannot change it.

## Development

```bash
uv sync
uv run pytest
```
