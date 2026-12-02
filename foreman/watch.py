"""Watch: did the release running in production make things better or worse? (F-11)

foreman knows when a PR reached production (drift), but not whether the product got better. The project knows its
own numbers. This module asks the project for metrics per release and compares the release in production with the
latest earlier release that had enough traffic. A clear regression becomes a drift finding (and through
`cycle analyze` an input of the next cycle).

The project provides one command (foreman.yaml):

    drift:
      watch:
        cmd: "uv run python -m tools.reports metrics --json {releases}"   # {releases}: release tags, shell-quoted
        timeout: 300
        min_samples: 10        # a metric needs this many samples in both releases
        rate_pp: 5             # rates (0..1): worse by >= this many percentage points -> regression
        relative_pct: 25       # other metrics: worse by >= this percent -> regression
        lookback: 5            # how many earlier releases to consider as the comparison point

and prints JSON on stdout (the last JSON object in the output is used):

    {"releases": {"rel-2026-12-02-2": {
        "landing_ok_rate": {"value": 0.95, "n": 63, "better": "up", "kind": "rate", "label": "landings ok"},
        "ticket_minutes_median": {"value": 8.1, "n": 21, "better": "down", "kind": "number", "label": "…"}}}}

`better` is "up" or "down"; `kind` is "rate" (a share 0..1) or anything else (compared relatively).
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from foreman import proc

DEFAULTS = {"timeout": 300, "min_samples": 10, "rate_pp": 5.0, "relative_pct": 25.0, "lookback": 5}


class WatchError(RuntimeError):
    pass


@dataclass
class Change:
    metric: str
    label: str
    before: float | None
    after: float | None
    n_before: int
    n_after: int
    kind: str
    better: str
    verdict: str  # "worse" | "better" | "same" | "too-few"

    def fmt(self, v: float | None) -> str:
        if v is None:
            return "—"
        return f"{v * 100:.1f}%" if self.kind == "rate" else f"{v:.4g}"

    def text(self) -> str:
        arrow = {"worse": "▼ worse", "better": "▲ better", "same": "≈", "too-few": "(too few samples)"}[self.verdict]
        return (f"{self.label}: {self.fmt(self.before)} → {self.fmt(self.after)}  {arrow}"
                f"  (n {self.n_before} → {self.n_after})")


@dataclass
class Comparison:
    current: str
    previous: str | None
    changes: list[Change] = field(default_factory=list)
    current_samples: int = 0
    note: str = ""

    @property
    def regressions(self) -> list[Change]:
        return [c for c in self.changes if c.verdict == "worse"]


def settings(raw: dict | None) -> dict:
    return {**DEFAULTS, **(raw or {})}


def fetch(cfg: dict, repo: Path, releases: list[str]) -> dict[str, dict[str, dict]]:
    """Run the project's metrics command for these releases; {release: {metric: {...}}}."""
    cmd = cfg["cmd"].replace("{releases}", " ".join(shlex.quote(r) for r in releases))
    res = proc.run(cmd, cwd=repo, timeout=float(cfg["timeout"]))
    if not res.ok:
        tail = " | ".join(l.strip() for l in res.output.splitlines()[-3:] if l.strip())[:300]
        raise WatchError(("timed out" if res.timed_out else f"exit {res.returncode}") + (f": {tail}" if tail else ""))
    data = _last_json(res.output)
    if not isinstance(data, dict) or not isinstance(data.get("releases"), dict):
        raise WatchError('the metrics command printed no JSON object with a "releases" key')
    return data["releases"]


def _last_json(output: str):
    """The last line-started JSON object in the output (tools may print progress lines before it)."""
    lines = output.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].lstrip().startswith("{"):
            try:
                return json.loads("\n".join(lines[i:]))
            except json.JSONDecodeError:
                continue
    return None


def _samples(metrics: dict) -> int:
    return max((int((m or {}).get("n") or 0) for m in metrics.values()), default=0)


def judge(before: dict | None, after: dict, cfg: dict) -> str:
    """worse / better / same / too-few for one metric."""
    min_n = int(cfg["min_samples"])
    if not before or before.get("value") is None or after.get("value") is None:
        return "too-few"
    if int(before.get("n") or 0) < min_n or int(after.get("n") or 0) < min_n:
        return "too-few"
    b, a = float(before["value"]), float(after["value"])
    up = (after.get("better") or before.get("better") or "up") == "up"
    gain = (a - b) if up else (b - a)  # > 0: better
    if after.get("kind") == "rate":
        limit = float(cfg["rate_pp"]) / 100
    else:
        limit = abs(b) * float(cfg["relative_pct"]) / 100 if b else float("inf")
    if gain <= -limit:
        return "worse"
    if gain >= limit:
        return "better"
    return "same"


def compare(current: str, earlier: list[str], data: dict[str, dict], cfg: dict) -> Comparison:
    """The current release against the newest earlier release with enough samples."""
    cur = data.get(current) or {}
    comp = Comparison(current, None, current_samples=_samples(cur))
    if comp.current_samples < int(cfg["min_samples"]):
        comp.note = f"too early: {comp.current_samples} sample(s) since {current} (need {cfg['min_samples']})"
        return comp
    prev = next((r for r in reversed(earlier) if _samples(data.get(r) or {}) >= int(cfg["min_samples"])), None)
    if prev is None:
        comp.note = f"no earlier release with >= {cfg['min_samples']} samples among {', '.join(earlier) or 'none'}"
        return comp
    comp.previous = prev
    before_all = data.get(prev) or {}
    for name, after in cur.items():
        after = after or {}
        before = before_all.get(name)
        comp.changes.append(Change(
            metric=name, label=str(after.get("label") or name),
            before=(before or {}).get("value"), after=after.get("value"),
            n_before=int((before or {}).get("n") or 0), n_after=int(after.get("n") or 0),
            kind=str(after.get("kind") or "number"), better=str(after.get("better") or "up"),
            verdict=judge(before, after, cfg)))
    return comp
