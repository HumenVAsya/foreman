# F-04: improvement cycles, decisions, inbox

**Status:** approved 2026-11-25 (owner), implemented
**Part of:** foreman improvements ([F-01 drift](./F-01-drift.md) · F-02 production metrics · F-03 Telegram · F-04)

## Why

The tech-debt roadmap was one long list built once from a code audit. Real problems found later (broken landings in ticket 26329, lost work on restarts) had no way into it, nothing marked the end of a plan, and decisions such as "PR-32 is not needed" lived only in a chat. Rationale and the discussion: [decision 0001](../decisions/0001-improvement-cycles.md).

## The cycle

```
signals (drift, prod logs, inbox, last retro)
  → analysis.md   what is true and what hurts (no plan yet)
  → plan.md       1-3 measurable goals, 5-8 roadmap PRs, each tied to a goal
  → approve       the owner, once per cycle; the plan is frozen
  → run           foreman as before: gates, review, risk tiers, deploy
  → close         when every PR is deployed OR the deadline (14 days) passed; retro.md
  ↻ the retro is input of the next analysis
```

- **Done = deployed.** A cycle closes on deployed PRs, not merged ones (`foreman status` / drift know the difference).
- **Unfinished work is not carried over automatically.** It goes back to the pool and competes in the next analysis.
- **Changing an approved plan:** `cycle amend` with a required reason, within `max_prs` (something in → something out). Every change is listed in the retro.
- **Interrupt lane:** a roadmap PR with `urgent: true` (production broken, security, data loss) runs outside the cycle.
- **Ideas and pains** go to [docs/inbox.md](../inbox.md), not into a running cycle.
- **Decisions** (what we do not do, what waits for what) are short records in [docs/decisions/](../decisions/README.md), so the next analysis does not propose them again.

## Files

```
docs/inbox.md                  anything, any time; the analysis triages it
docs/decisions/NNNN-slug.md    one decision each: context, decision, consequences
docs/cycles/<YYYY-MM-Cn>/
  analysis-input.md            generated facts (cycle analyze): drift, roadmap status, inbox, decisions, last retro
  analysis.md                  written analysis
  plan.md                      YAML front matter (status, goals, prs, to_specify, amendments, deadline) + text
  retro.md                     draft generated at close (facts), then completed by hand
```

## Commands

```bash
foreman cycle new 2026-12-C2       # scaffold analysis.md + plan.md
foreman cycle analyze              # regenerate analysis-input.md from drift, status, inbox, decisions, retro
foreman cycle status               # goals, PRs and where each one is, deadline, close condition
foreman cycle approve              # validate and freeze the draft; sets the deadline
foreman cycle amend --add PR-21 --remove PR-20 --goal G2 --reason "…"
foreman cycle close                # retro.md draft with facts, status closed
```

**Approval refuses** a plan without goals or measures, with more than 3 goals or more than `max_prs` PRs, with PRs that are not in `roadmap.yaml` or already merged, and while `to_specify` lists work that has no roadmap spec yet: an approved plan must be executable by foreman as it is.

**Selection.** Without `docs/cycles/` foreman behaves as before. Once a cycle exists, `next` and `run --next` pick only PRs of the approved cycle (by impact ÷ effort inside it) plus `urgent` ones; with no approved cycle only urgent PRs run. `run --pr X` stays an explicit override.

**Drift** reports an overdue cycle (🟡), a cycle ready to close (ℹ️), an invalid plan file (🔴) and "no approved cycle" (ℹ️).

## Not in F-04

- An agent that writes `analysis.md` and the draft plan from `analysis-input.md` (F-04b, on top of the agents module).
- Asking the owner when a planned PR looks obsolete before it starts (extends spec refresh, with F-03 Telegram).
