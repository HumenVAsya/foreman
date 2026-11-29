"""Decision 0014: `--auto-approve reviewed` merges any tier unless a hard override applies."""

from dataclasses import replace

from tools.foreman.backlog import RoadmapPR
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.risk import GREEN, RED, YELLOW, Issue, ReviewVerdict, RiskResult, score


def _pipe(policy, backlog, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    pol = replace(policy, work_dir=tmp_path / "wd")
    return Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))


def _ok(*names):
    return ReviewVerdict(True, reviewers=list(names) or ["a"])


def test_red_from_points_merges_with_two_reviewers(policy, backlog, tmp_path):
    pipe = _pipe(policy, backlog, tmp_path)
    red = RiskResult(7, RED, ["+3 golden/snapshot output changed"])
    assert pipe._can_local_auto_merge(red, _ok("carbon-medium", "carbon-high"), "reviewed", sensitive=True)


def test_red_with_one_reviewer_waits(policy, backlog, tmp_path):
    pipe = _pipe(policy, backlog, tmp_path)
    red = RiskResult(7, RED, [])
    assert not pipe._can_local_auto_merge(red, _ok("carbon-medium"), "reviewed")


def test_green_and_yellow_merge_with_one_reviewer(policy, backlog, tmp_path):
    pipe = _pipe(policy, backlog, tmp_path)
    for tier in (GREEN, YELLOW):
        assert pipe._can_local_auto_merge(RiskResult(2, tier, []), _ok("a"), "reviewed")


def test_hard_override_always_waits(policy, backlog, tmp_path):
    pipe = _pipe(policy, backlog, tmp_path)
    red = RiskResult(9, RED, [], hard=["human-only paths touched (package.json)"])
    assert not pipe._can_local_auto_merge(red, _ok("a", "b"), "reviewed")


def test_major_concern_or_incomplete_review_waits(policy, backlog, tmp_path):
    pipe = _pipe(policy, backlog, tmp_path)
    y = RiskResult(3, YELLOW, [])
    major = ReviewVerdict(True, issues=[Issue("major", "bug")], reviewers=["a", "b"])
    assert not pipe._can_local_auto_merge(y, major, "reviewed")
    incomplete = ReviewVerdict(True, reviewers=["a", "b"], complete=False, incomplete_reasons=["x"])
    assert not pipe._can_local_auto_merge(y, incomplete, "reviewed")
    minor = ReviewVerdict(True, issues=[Issue("minor", "nit")], reviewers=["a"])
    assert pipe._can_local_auto_merge(y, minor, "reviewed")


def test_yellow_mode_unchanged_for_red(policy, backlog, tmp_path):
    pipe = _pipe(policy, backlog, tmp_path)
    assert not pipe._can_local_auto_merge(RiskResult(7, RED, []), _ok("a", "b"), "yellow")


def test_score_lists_hard_overrides(policy):
    pr = RoadmapPR(id="PR-98", title="t", impact=1, effort=1, change_type="safe")
    d = analyze([FileChange("package.json", 5, 0), FileChange("app/x.py", 5, 0)], policy)
    r = score(pr, policy, d, ReviewVerdict(True))
    assert r.tier == RED and any("package.json" in h for h in r.hard)
    switch = RoadmapPR(id="PR-97", title="t", impact=1, effort=1, change_type="enforce")
    r2 = score(switch, policy, analyze([FileChange("app/x.py", 5, 0)], policy), ReviewVerdict(True))
    assert any("enforce" in h for h in r2.hard)
    plain = score(pr, policy, analyze([FileChange("app/x.py", 5, 0)], policy), ReviewVerdict(True))
    assert plain.hard == []
