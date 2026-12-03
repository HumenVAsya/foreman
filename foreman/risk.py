"""Risk scoring: static (roadmap) + dynamic (diff, review, attempts) -> tier."""

from __future__ import annotations

from dataclasses import dataclass, field

from foreman.backlog import RoadmapPR
from foreman.config import Policy
from foreman.diffstat import DiffReport

GREEN, YELLOW, RED, BLOCKED = "green", "yellow", "red", "blocked"
EMOJI = {GREEN: "🟢", YELLOW: "🟡", RED: "🔴", BLOCKED: "⛔"}


SEVERITIES = ("blocker", "major", "minor")


@dataclass
class Issue:
    severity: str  # blocker | major | minor
    problem: str
    file: str = ""
    evidence: str = ""
    reviewer: str = ""

    def text(self) -> str:
        where = f"{self.file}: " if self.file else ""
        who = f" ({self.reviewer})" if self.reviewer else ""
        ev = f" — evidence: {self.evidence}" if self.evidence else ""
        return f"[{self.severity}] {where}{self.problem}{ev}{who}"


@dataclass
class ReviewVerdict:
    approve: bool
    concerns: list[str] = field(default_factory=list)
    summary: str = ""
    available: bool = True
    issues: list[Issue] = field(default_factory=list)
    checklist: dict[str, dict] = field(default_factory=dict)
    complete: bool = True  # False: diff truncated, or a requested reviewer was unavailable
    incomplete_reasons: list[str] = field(default_factory=list)
    reviewers: list[str] = field(default_factory=list)
    inconsistent: bool = False  # the model's own "approve" contradicted its concerns/checklist

    def __post_init__(self) -> None:
        # Legacy / plain-string concerns count as "major" so nothing slips through as a nit.
        if self.available and self.concerns and not self.issues:
            self.issues = [Issue("major", c) for c in self.concerns]
        if self.issues and not self.concerns:
            self.concerns = [i.text() for i in self.issues]

    def count(self, severity: str) -> int:
        return sum(1 for i in self.issues if i.severity == severity)

    @property
    def serious(self) -> bool:
        return self.count("blocker") > 0 or self.count("major") > 0


@dataclass
class RiskResult:
    score: int
    tier: str
    reasons: list[str]
    # Reasons that always need the owner, whatever the reviewers say (decision 0014). Points alone never land here.
    hard: list[str] = field(default_factory=list)

    def label(self) -> str:
        return f"{EMOJI[self.tier]} {self.tier} ({self.score})"


def static_score(pr: RoadmapPR, policy: Policy) -> tuple[int, list[str]]:
    r = policy.risk
    pts = int(r.get("static", {}).get(pr.change_type, 3))
    reasons = [f"+{pts} change_type={pr.change_type}"]
    if pr.impact >= int(r.get("high_impact_threshold", 4)):
        hip = int(r.get("high_impact_points", 1))
        pts += hip
        reasons.append(f"+{hip} impact={pr.impact}")
    return pts, reasons


def tier_for(score: int, policy: Policy) -> str:
    t = policy.risk.get("tiers", {})
    if score <= int(t.get("green_max", 2)):
        return GREEN
    if score <= int(t.get("yellow_max", 4)):
        return YELLOW
    return RED


def score(
    pr: RoadmapPR,
    policy: Policy,
    diff: DiffReport | None = None,
    review: ReviewVerdict | None = None,
    attempts: int = 1,
    golden_changed: bool = False,
    test_findings: list[str] | None = None,
    secret_findings: list[str] | None = None,
    tests_prove_nothing: bool = False,
    acceptance_unproven: int = 0,
    acceptance_total: int = 0,
) -> RiskResult:
    pts, reasons = static_score(pr, policy)
    dyn = policy.risk.get("dynamic", {})

    if diff is not None:
        if diff.sensitive:
            p = int(dyn.get("sensitive_paths", 2))
            pts += p
            reasons.append(f"+{p} sensitive: {', '.join(sorted(set(diff.sensitive)))}")
        per = int(dyn.get("per_lines", 300)) or 300
        size_pts = int(diff.weighted_lines // per)
        if size_pts:
            pts += size_pts
            reasons.append(f"+{size_pts} size: {diff.changed_lines} changed lines "
                           f"(weighted {diff.weighted_lines:.0f}; tests/scripts discounted)")
        if not diff.tests_changed and pr.change_type not in ("docs",):
            p = int(dyn.get("no_tests", 2))
            pts += p
            reasons.append(f"+{p} no tests added/changed")
    if review is not None:
        if not review.available:
            p = int(dyn.get("reviewer_concerns", 2))
            pts += p
            reasons.append(f"+{p} reviewer: unavailable (no independent review)")
        elif not review.approve or review.serious:
            p = int(dyn.get("reviewer_concerns", 2))
            pts += p
            what = "rejected" if not review.approve else "approved with major concerns"
            sev = ", ".join(f"{review.count(s)} {s}" for s in SEVERITIES if review.count(s))
            reasons.append(f"+{p} reviewer: {what}" + (f" ({sev})" if sev else ""))
        elif review.count("minor"):
            p = int(dyn.get("reviewer_minor", 0))
            if p:
                pts += p
                reasons.append(f"+{p} reviewer: {review.count('minor')} minor concern(s)")
        if review.available and not review.complete:
            p = int(dyn.get("reviewer_incomplete", 2))
            pts += p
            reasons.append(f"+{p} review incomplete: {'; '.join(review.incomplete_reasons) or 'unknown'}")
    if tests_prove_nothing:
        # F-10: every changed test passes on base without the change: the tests do not prove what the PR does
        p = int(dyn.get("tests_pass_on_base", 2))
        pts += p
        reasons.append(f"+{p} changed tests pass on base without the change (they do not prove it)")
    if acceptance_unproven:
        # F-12: a criterion of the spec is not proven by a named test that fails on base
        p = int(dyn.get("acceptance_unproven", 2))
        pts += p
        reasons.append(f"+{p} acceptance: {acceptance_unproven} of {acceptance_total} criteria not proven "
                       "by a named test that fails on base")
    if attempts >= 2:
        p = int(dyn.get("retries", 1))
        pts += p
        reasons.append(f"+{p} needed {attempts} attempts")
    golden = sorted(set(diff.golden)) if diff is not None else []
    if golden_changed or golden:
        p = int(dyn.get("golden_changed", 3))
        pts += p
        reasons.append(f"+{p} golden/snapshot output changed" + (f": {', '.join(golden[:5])}" if golden else ""))

    tier = tier_for(pts, policy)

    # hard overrides: every one that applies is listed, even when an earlier one already made the PR red
    if diff is not None and diff.forbidden:
        reasons.append(f"BLOCKED: forbidden paths touched: {', '.join(diff.forbidden)}")
        return RiskResult(pts, BLOCKED, reasons)
    overrides: list[str] = []
    if review is not None and review.available and review.count("blocker"):
        overrides.append("reviewer reported a blocker")
    if diff is not None and diff.human:
        overrides.append(f"human-only paths touched ({', '.join(sorted(set(diff.human)))})")
    if golden:
        # F-09: a rewritten golden expectation changes the project output; the owner checks it (a reviewer
        # approval is not enough, and the implementer must not regenerate expectations to make tests pass)
        overrides.append("golden/snapshot expectations rewritten")
    if test_findings:
        overrides.append("test suite possibly weakened")
    if secret_findings:
        overrides.append("possible secret or personal data added")
    if pr.manual_only:
        overrides.append("manual_only")
    if pr.change_type in ("enforce", "breaking_config"):
        overrides.append(f"change_type={pr.change_type} (switches behaviour or configuration in production)")
    max_lines = int(policy.risk.get("max_changed_lines", 1500))
    if diff is not None and diff.weighted_lines > max_lines:
        overrides.append(f"diff > {max_lines} weighted lines")
    for o in overrides:
        reasons.append(f"override: {o} -> red")
    if overrides:
        tier = RED
    reasons += [f"tests: {f}" for f in test_findings or []]
    reasons += [f"secrets: {f}" for f in secret_findings or []]
    return RiskResult(pts, tier, reasons, hard=overrides)
