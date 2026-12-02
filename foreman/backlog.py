"""Roadmap backlog: loading, validation, ordering and readiness."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

CHANGE_TYPES = {
    "tests_only",
    "docs",
    "safe",
    "flag",
    "shadow",
    "architecture",
    "enforce",
    "breaking_config",
}

_ID_RE = re.compile(r"^PR-\d{2}[a-z]?$")


class BacklogError(ValueError):
    pass


@dataclass(frozen=True)
class RoadmapPR:
    id: str
    title: str
    impact: int
    effort: int
    change_type: str
    closes: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    soak_days: int = 0
    manual_only: bool = False
    spec: str | None = None
    verify: tuple[str, ...] = ()
    docs_exempt: tuple[str, ...] = ()  # docs rules (foreman.yaml docs.rules) this PR may skip
    dormant: str | None = None  # what stays OFF after the merge, e.g. "TICKET_RETRY_ENABLED=false"
    urgent: bool = False        # interrupt lane: may run outside the approved cycle (docs/features/F-04-cycles.md)

    @property
    def priority(self) -> float:
        return self.impact / self.effort

    @property
    def spec_id(self) -> str:
        return self.spec or self.id

    @property
    def slug(self) -> str:
        s = re.sub(r"[^a-z0-9]+", "-", self.title.lower()).strip("-")
        return s[:40].rstrip("-")

    @property
    def branch(self) -> str:
        return f"foreman/{self.id.lower()}-{self.slug}"


class Backlog:
    def __init__(self, items: list[RoadmapPR]):
        self._items = {p.id: p for p in items}
        if len(self._items) != len(items):
            raise BacklogError("duplicate PR ids in roadmap")
        self._validate()
        self._order = self._topological()

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls, path: Path) -> "Backlog":
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        items = []
        for entry in raw.get("prs", []):
            items.append(
                RoadmapPR(
                    id=entry["id"],
                    title=entry["title"],
                    impact=int(entry["impact"]),
                    effort=int(entry["effort"]),
                    change_type=entry["change_type"],
                    closes=tuple(entry.get("closes", [])),
                    depends_on=tuple(entry.get("depends_on", [])),
                    soak_days=int(entry.get("soak_days", 0)),
                    manual_only=bool(entry.get("manual_only", False)),
                    spec=entry.get("spec"),
                    verify=tuple(entry.get("verify", [])),
                    docs_exempt=tuple(entry.get("docs_exempt", [])),
                    dormant=str(entry["dormant"]) if entry.get("dormant") else None,
                    urgent=bool(entry.get("urgent", False)),
                )
            )
        return cls(items)

    # -------------------------------------------------------------- validate
    def _validate(self) -> None:
        for p in self._items.values():
            if not _ID_RE.match(p.id):
                raise BacklogError(f"{p.id}: invalid id format")
            if p.change_type not in CHANGE_TYPES:
                raise BacklogError(f"{p.id}: unknown change_type '{p.change_type}'")
            if not (1 <= p.impact <= 5 and 1 <= p.effort <= 5):
                raise BacklogError(f"{p.id}: impact/effort must be 1..5")
            for dep in p.depends_on:
                if dep not in self._items:
                    raise BacklogError(f"{p.id}: unknown dependency {dep}")
                if dep == p.id:
                    raise BacklogError(f"{p.id}: depends on itself")

    def _topological(self) -> list[str]:
        # Kahn's algorithm; ties broken by priority desc, then id.
        indeg = {i: len(p.depends_on) for i, p in self._items.items()}
        children: dict[str, list[str]] = {i: [] for i in self._items}
        for p in self._items.values():
            for dep in p.depends_on:
                children[dep].append(p.id)
        ready = [i for i, d in indeg.items() if d == 0]
        order: list[str] = []
        while ready:
            ready.sort(key=lambda i: (-self._items[i].priority, i))
            cur = ready.pop(0)
            order.append(cur)
            for ch in children[cur]:
                indeg[ch] -= 1
                if indeg[ch] == 0:
                    ready.append(ch)
        if len(order) != len(self._items):
            cyclic = sorted(set(self._items) - set(order))
            raise BacklogError(f"dependency cycle among: {', '.join(cyclic)}")
        return order

    # --------------------------------------------------------------- queries
    def __iter__(self):
        return (self._items[i] for i in self._order)

    def in_file_order(self) -> list[RoadmapPR]:
        """PRs in the order they are listed in roadmap.yaml (for documents; `iter` is dependency order)."""
        return list(self._items.values())

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, pr_id: str) -> bool:
        return pr_id in self._items

    def get(self, pr_id: str) -> RoadmapPR:
        try:
            return self._items[pr_id]
        except KeyError:
            raise BacklogError(f"unknown PR id {pr_id}") from None

    def blockers(
        self,
        pr: RoadmapPR,
        merged: dict[str, datetime],
        now: datetime | None = None,
        released: dict[str, datetime] | None = None,
    ) -> list[str]:
        """Human-readable reasons why `pr` cannot start yet (empty = ready).

        Soak time counts from the merge of the dependencies, or, when `released` is given (policy
        soak_from: release), from the first release tag that shipped them: shadow-mode logs only exist once
        the code actually runs in production.
        """
        now = now or datetime.now(timezone.utc)
        reasons = [f"waits for {d}" for d in pr.depends_on if d not in merged]
        if not reasons and pr.soak_days and pr.depends_on:
            if released is not None:
                unreleased = [d for d in pr.depends_on if d not in released]
                if unreleased:
                    return [f"waits for a release containing {', '.join(unreleased)} "
                            f"(scripts/release.sh, then deploy), then {pr.soak_days}d soak"]
                last = max(released[d] for d in pr.depends_on)
                what = "after release of deps"
            else:
                last = max(merged[d] for d in pr.depends_on)
                what = "after deps"
            due = last + timedelta(days=pr.soak_days)
            if now < due:
                reasons.append(f"soak until {due:%Y-%m-%d} ({pr.soak_days}d {what})")
        return reasons

    def ready(
        self,
        merged: dict[str, datetime],
        now: datetime | None = None,
        released: dict[str, datetime] | None = None,
    ) -> list[RoadmapPR]:
        out = [
            p for p in self if p.id not in merged and not self.blockers(p, merged, now, released)
        ]
        return sorted(out, key=lambda p: (-p.priority, p.id))


def extract_spec(markdown: str, pr_id: str) -> str:
    """Return the '## <pr_id>: ...' section of the roadmap markdown."""
    pattern = re.compile(rf"^## {re.escape(pr_id)}:.*?(?=^## |^# |\Z)", re.M | re.S)
    m = pattern.search(markdown)
    if not m:
        raise BacklogError(f"section '## {pr_id}:' not found in roadmap markdown")
    return m.group(0).strip()
