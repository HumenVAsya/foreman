"""Improvement cycles (docs/foreman/F-04-cycles.md): analyse -> plan -> approve -> run -> close.

A cycle lives in docs/cycles/<id>/: plan.md (YAML front matter + free text), analysis.md, retro.md.
Once any cycle exists, `next` / `run --next` only pick PRs of the approved cycle, plus roadmap PRs marked
`urgent: true` (interrupt lane). A cycle closes when every PR is deployed or its deadline has passed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from tools.foreman.backlog import Backlog, RoadmapPR
from tools.foreman.config import Policy

STATUSES = ("draft", "approved", "closed")
DEFAULT_DEADLINE_DAYS = 14
DEFAULT_MAX_PRS = 8
_FRONT_RE = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
_ID_RE = re.compile(r"^\d{4}-\d{2}-C\d+$")


class CycleError(ValueError):
    pass


@dataclass
class Cycle:
    path: Path                     # docs/cycles/<id>/plan.md
    meta: dict[str, Any]
    body: str = ""

    @property
    def id(self) -> str:
        return str(self.meta.get("id") or self.path.parent.name)

    @property
    def status(self) -> str:
        return str(self.meta.get("status", "draft"))

    @property
    def goals(self) -> list[dict[str, Any]]:
        return list(self.meta.get("goals") or [])

    @property
    def prs(self) -> list[dict[str, Any]]:
        return list(self.meta.get("prs") or [])

    @property
    def pr_ids(self) -> list[str]:
        return [str(p["id"]) for p in self.prs]

    @property
    def to_specify(self) -> list[dict[str, Any]]:
        return list(self.meta.get("to_specify") or [])

    @property
    def max_prs(self) -> int:
        return int(self.meta.get("max_prs", DEFAULT_MAX_PRS))

    @property
    def deadline(self) -> date | None:
        d = self.meta.get("deadline")
        return _as_date(d) if d else None

    @property
    def dir(self) -> Path:
        return self.path.parent

    def save(self) -> None:
        front = yaml.safe_dump(self.meta, sort_keys=False, allow_unicode=True, width=110).rstrip()
        self.path.write_text(f"---\n{front}\n---\n{self.body}", encoding="utf-8")


def local_today() -> date:
    """Today on the owner's clock: approvals and deadlines are calendar days where the owner is, not UTC."""
    return datetime.now().astimezone().date()


def _as_date(v: Any) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def cycles_dir(policy: Policy) -> Path:
    return policy.repo_root / "docs" / "cycles"


def load(path: Path) -> Cycle:
    m = _FRONT_RE.match(path.read_text(encoding="utf-8"))
    if not m:
        raise CycleError(f"{path}: plan.md must start with a YAML front matter block (--- … ---)")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise CycleError(f"{path}: invalid YAML front matter ({str(e).splitlines()[0]}); quote values with ': '") from e
    if not isinstance(meta, dict):
        raise CycleError(f"{path}: the front matter must be a mapping")
    if meta.get("status", "draft") not in STATUSES:
        raise CycleError(f"{path}: status must be one of {', '.join(STATUSES)}")
    return Cycle(path, meta, m.group(2))


def all_cycles(policy: Policy) -> list[Cycle]:
    root = cycles_dir(policy)
    if not root.is_dir():
        return []
    return [load(p) for p in sorted(root.glob("*/plan.md"))]


def active(cycles: list[Cycle]) -> Cycle | None:
    """The approved, not yet closed cycle (at most one)."""
    open_ = [c for c in cycles if c.status == "approved"]
    if len(open_) > 1:
        raise CycleError(f"more than one approved cycle: {', '.join(c.id for c in open_)}; close one")
    return open_[0] if open_ else None


def current(cycles: list[Cycle]) -> Cycle | None:
    """What `cycle status` shows by default: the approved cycle, else the newest draft, else the newest one."""
    return active(cycles) or next((c for c in reversed(cycles) if c.status == "draft"), None) or (
        cycles[-1] if cycles else None)


def get(policy: Policy, cycle_id: str | None) -> Cycle:
    cycles = all_cycles(policy)
    if cycle_id:
        for c in cycles:
            if c.id == cycle_id:
                return c
        raise CycleError(f"no cycle {cycle_id} in {cycles_dir(policy)}")
    c = current(cycles)
    if not c:
        raise CycleError("no cycles yet: uv run python -m tools.foreman cycle new <YYYY-MM-Cn>")
    return c


# ------------------------------------------------------------------------------------------- selection
def filter_ready(policy: Policy, ready: list[RoadmapPR]) -> tuple[list[RoadmapPR], str]:
    """Restrict ready PRs to the approved cycle (+ urgent ones). Returns (prs, note for the user).

    No docs/cycles/ at all: everything stays as before (cycles are opt-in).
    """
    cycles = all_cycles(policy)
    if not cycles:
        return ready, ""
    act = active(cycles)
    urgent = [p for p in ready if p.urgent]
    if not act:
        note = "no approved cycle: only urgent PRs run (uv run python -m tools.foreman cycle status)"
        return urgent, note
    allowed = set(act.pr_ids)
    picked = urgent + [p for p in ready if p.id in allowed and not p.urgent]
    skipped = len(ready) - len(picked)
    note = f"cycle {act.id}" + (f": {skipped} ready PR(s) outside the cycle wait" if skipped else "")
    return picked, note


# --------------------------------------------------------------------------------------------- actions
PLAN_TEMPLATE = """---
id: {id}
status: draft
deadline_days: {days}
max_prs: {max_prs}
goals:
  - id: G1
    text: what this cycle changes, in one sentence
    measure: how you will see it (a number before -> after)
prs: []          # - {{id: PR-23, goal: G1}}
to_specify: []   # - {{name: short-name, goal: G1, why: …}}  work without a roadmap spec yet; approve refuses
amendments: []
---
# Cycle {id}

Why these goals, what is deliberately left out. Input: [analysis](./analysis.md).
"""

ANALYSIS_TEMPLATE = """# Cycle {id}: analysis

What the analysis saw, before any plan: drift, signals from production, inbox, last retro.
Facts collected by `foreman cycle analyze`: [analysis-input.md](./analysis-input.md).

## State

## What hurts

## Candidates
"""


def new(policy: Policy, cycle_id: str) -> Path:
    if not _ID_RE.match(cycle_id):
        raise CycleError("cycle id must look like 2026-12-C2 (year-month-C<number>)")
    d = cycles_dir(policy) / cycle_id
    if d.exists():
        raise CycleError(f"{d} already exists")
    d.mkdir(parents=True)
    (d / "plan.md").write_text(PLAN_TEMPLATE.format(id=cycle_id, days=DEFAULT_DEADLINE_DAYS,
                                                     max_prs=DEFAULT_MAX_PRS), encoding="utf-8")
    (d / "analysis.md").write_text(ANALYSIS_TEMPLATE.format(id=cycle_id), encoding="utf-8")
    return d


def validate(c: Cycle, backlog: Backlog, merged: set[str]) -> list[str]:
    """Problems that block approval (empty = ok)."""
    errors = []
    goal_ids = {str(g.get("id")) for g in c.goals}
    if not c.goals:
        errors.append("no goals: a cycle needs 1-3 measurable goals")
    if len(c.goals) > 3:
        errors.append(f"{len(c.goals)} goals: keep it to 1-3")
    for g in c.goals:
        if not str(g.get("measure") or "").strip():
            errors.append(f"goal {g.get('id')}: 'measure' is empty")
    if not c.prs:
        errors.append("no PRs")
    if len(c.prs) > c.max_prs:
        errors.append(f"{len(c.prs)} PRs > max_prs {c.max_prs}")
    for p in c.prs:
        pid = str(p.get("id"))
        if pid not in backlog:
            errors.append(f"{pid} is not in roadmap.yaml")
        elif pid in merged:
            errors.append(f"{pid} is already merged")
        if str(p.get("goal")) not in goal_ids:
            errors.append(f"{pid}: goal '{p.get('goal')}' is not one of {sorted(goal_ids)}")
    if c.to_specify:
        names = ", ".join(str(t.get("name")) for t in c.to_specify)
        errors.append(f"to_specify is not empty ({names}): add them to roadmap.yaml with a spec, then list them in prs")
    return errors


def approve(policy: Policy, backlog: Backlog, merged: set[str], cycle_id: str | None,
            today: date | None = None) -> Cycle:
    c = get(policy, cycle_id)
    if c.status != "draft":
        raise CycleError(f"{c.id} is {c.status}, only a draft can be approved")
    other = active(all_cycles(policy))
    if other:
        raise CycleError(f"{other.id} is still approved: close it first (cycle close {other.id})")
    errors = validate(c, backlog, merged)
    if errors:
        raise CycleError(f"{c.id} cannot be approved:\n- " + "\n- ".join(errors))
    today = today or local_today()
    days = int(c.meta.get("deadline_days", DEFAULT_DEADLINE_DAYS))
    c.meta.update(status="approved", approved=today.isoformat(), deadline=(today + timedelta(days=days)).isoformat())
    c.save()
    return c


def amend(policy: Policy, backlog: Backlog, cycle_id: str | None, add: list[str], remove: list[str],
          goal: str | None, reason: str, today: date | None = None) -> Cycle:
    """Change an approved plan: the reason is required, and the plan stays within max_prs."""
    c = get(policy, cycle_id)
    if c.status != "approved":
        raise CycleError(f"{c.id} is {c.status}: edit the draft directly, closed cycles are history")
    if not reason.strip():
        raise CycleError("--reason is required: the retro reads why the plan changed")
    prs = c.prs
    for pid in remove:
        if pid not in [str(p["id"]) for p in prs]:
            raise CycleError(f"{pid} is not in {c.id}")
        prs = [p for p in prs if str(p["id"]) != pid]
    goal_ids = [str(g.get("id")) for g in c.goals]
    for pid in add:
        if pid not in backlog:
            raise CycleError(f"{pid} is not in roadmap.yaml")
        if pid in [str(p["id"]) for p in prs]:
            raise CycleError(f"{pid} is already in {c.id}")
        g = goal or (goal_ids[0] if len(goal_ids) == 1 else None)
        if g not in goal_ids:
            raise CycleError(f"--goal is required (one of {goal_ids})")
        prs.append({"id": pid, "goal": g})
    if len(prs) > c.max_prs:
        raise CycleError(f"{len(prs)} PRs > max_prs {c.max_prs}: something has to go out (--remove)")
    today = today or local_today()
    c.meta["prs"] = prs
    c.meta.setdefault("amendments", [])
    c.meta["amendments"] = list(c.meta["amendments"] or []) + [
        {"date": today.isoformat(), "add": add, "remove": remove, "reason": reason.strip()}]
    c.save()
    return c


def close_reason(c: Cycle, where: dict[str, str], today: date) -> str | None:
    """Why the cycle can close now, or None."""
    if c.prs and all(where.get(pid) == "deployed" for pid in c.pr_ids):
        return "every PR is deployed"
    if c.deadline and today > c.deadline:
        return f"deadline {c.deadline} has passed"
    return None


def close(policy: Policy, cycle_id: str | None, where: dict[str, str], drift_counts: dict[str, int],
          today: date | None = None) -> Cycle:
    c = get(policy, cycle_id)
    if c.status != "approved":
        raise CycleError(f"{c.id} is {c.status}, only an approved cycle can be closed")
    today = today or local_today()
    retro = c.dir / "retro.md"
    if not retro.exists():
        retro.write_text(render_retro(c, where, drift_counts, today), encoding="utf-8")
    c.meta.update(status="closed", closed=today.isoformat())
    c.save()
    return c


def render_retro(c: Cycle, where: dict[str, str], drift_counts: dict[str, int], today: date) -> str:
    goal_text = {str(g.get("id")): g for g in c.goals}
    lines = [f"# Cycle {c.id}: retro", "",
             f"Closed {today} (approved {c.meta.get('approved')}, deadline {c.meta.get('deadline')}). "
             "Facts below are generated; fill in the rest.", "", "## Goals", ""]
    for gid, g in goal_text.items():
        lines.append(f"- **{gid}** {g.get('text')} — measure: {g.get('measure')} — result: _fill in_")
    lines += ["", "## PRs", "", "| PR | Goal | Where |", "|---|---|---|"]
    for p in c.prs:
        lines.append(f"| {p['id']} | {p.get('goal')} | {where.get(str(p['id'])) or 'not merged'} |")
    carry = [pid for pid in c.pr_ids if where.get(pid) != "deployed"]
    lines += ["", "## Carried over (back to the pool, not automatically into the next cycle)", ""]
    lines += [f"- {pid}" for pid in carry] or ["- nothing"]
    am = c.meta.get("amendments") or []
    lines += ["", f"## Plan changes: {len(am)}", ""]
    lines += [f"- {a['date']}: +{a.get('add') or []} −{a.get('remove') or []} — {a.get('reason')}" for a in am] or ["- none"]
    lines += ["", f"## Drift at close: {drift_counts.get('red', 0)} red · {drift_counts.get('warn', 0)} warn · "
              f"{drift_counts.get('info', 0)} info", "", "## What went well", "", "## What did not", "",
              "## Lessons (rules for foreman / agents)", ""]
    return "\n".join(lines) + "\n"


def render_status(c: Cycle, where: dict[str, str], today: date) -> str:
    head = f"cycle {c.id}  [{c.status}]"
    if c.status == "approved":
        left = (c.deadline - today).days if c.deadline else None
        head += f"  approved {c.meta.get('approved')} · deadline {c.deadline}" + (
            f" ({left} days left)" if left is not None and left >= 0 else " (overdue)")
    lines = [head, ""]
    for g in c.goals:
        lines.append(f"{g.get('id')}: {g.get('text')}")
        lines.append(f"    measure: {g.get('measure')}")
        for p in c.prs:
            if str(p.get("goal")) == str(g.get("id")):
                lines.append(f"    {p['id']:<8} {where.get(str(p['id'])) or 'not merged'}")
    if c.to_specify:
        lines += ["", "to specify before approval:"]
        lines += [f"    {t.get('name')} ({t.get('goal')}): {t.get('why', '')}" for t in c.to_specify]
    am = c.meta.get("amendments") or []
    if am:
        lines += ["", f"plan changes: {len(am)}"]
    if c.status == "approved":
        why = close_reason(c, where, today)
        lines += ["", f"ready to close: {why} (cycle close {c.id})" if why else
                  f"open: closes when every PR is deployed or after {c.deadline}"]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------- analysis
def analysis_input(policy: Policy, c: Cycle, drift_text: str, status_text: str) -> Path:
    """Collect the facts the analysis starts from into docs/cycles/<id>/analysis-input.md (regenerated)."""
    root = policy.repo_root
    parts = [f"# Cycle {c.id}: analysis input", "",
             f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by `foreman cycle analyze`; do not edit.",
             "", "## Drift", "", "```", drift_text.strip(), "```", "", "## Roadmap status", "", "```",
             status_text.strip(), "```", ""]
    inbox = root / "docs" / "inbox.md"
    parts += ["## Inbox", "", inbox.read_text(encoding="utf-8").strip() if inbox.exists() else "_no docs/inbox.md_", ""]
    dec = root / "docs" / "decisions"
    parts += ["## Decisions", ""]
    for p in sorted(dec.glob("[0-9]*.md")) if dec.is_dir() else []:
        first = p.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
        parts.append(f"- [{first}](../../decisions/{p.name})")
    prev = [x for x in all_cycles(policy) if x.status == "closed" and x.id != c.id]
    if prev and (prev[-1].dir / "retro.md").exists():
        parts += ["", f"## Previous retro ({prev[-1].id})", "", (prev[-1].dir / "retro.md").read_text(encoding="utf-8")]
    out = c.dir / "analysis-input.md"
    out.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return out

