from tools.foreman.backlog import RoadmapPR
from tools.foreman.diffstat import FileChange, analyze, parse_numstat
from tools.foreman.risk import BLOCKED, GREEN, RED, YELLOW, ReviewVerdict, score


def mk(ct="safe", impact=3, manual=False):
    return RoadmapPR(id="PR-05", title="x", impact=impact, effort=1, change_type=ct, manual_only=manual)


def diff(policy, *paths, lines=10):
    return analyze([FileChange(p, lines, 0) for p in paths], policy)


OK = ReviewVerdict(approve=True)


def test_parse_numstat_handles_binary_and_renames():
    files = parse_numstat("3\t1\tapp/a.py\n-\t-\tassets/x.png\n2\t2\tapp/{old => new}.py\n")
    assert [(f.path, f.added, f.deleted) for f in files] == [
        ("app/a.py", 3, 1), ("assets/x.png", 0, 0), ("app/new.py", 2, 2)]


def test_path_classification(policy):
    rep = diff(policy, "app/workers/tracker.py", "tests/test_x.py", ".github/workflows/ci.yml")
    assert rep.sensitive == ["app/workers/tracker.py"]
    assert rep.forbidden == [".github/workflows/ci.yml"]
    assert rep.tests_changed


def test_small_safe_change_with_tests_is_green(policy):
    r = score(mk(), policy, diff(policy, "app/routers/health.py", "tests/test_health.py"), OK)
    assert r.tier == GREEN, r.reasons


def test_missing_tests_bumps_to_yellow(policy):
    r = score(mk(), policy, diff(policy, "app/routers/health.py"), OK)
    assert r.tier == YELLOW and any("no tests" in x for x in r.reasons)


def test_sensitive_path_and_high_impact(policy):
    r = score(mk(impact=4), policy, diff(policy, "app/services/scraper.py", "tests/t.py"), OK)
    # safe(1) + impact(1) + sensitive(2) = 4
    assert (r.score, r.tier) == (4, YELLOW)


def test_reviewer_concerns_add_points(policy):
    bad = ReviewVerdict(approve=False, concerns=["missing await"])
    r = score(mk(), policy, diff(policy, "app/x.py", "tests/t.py"), bad)
    assert r.tier == YELLOW


def test_enforce_is_red(policy):
    assert score(mk(ct="enforce"), policy).tier == RED


def test_manual_only_overrides_to_red(policy):
    r = score(mk(ct="tests_only", manual=True), policy, diff(policy, "tests/t.py"), OK)
    assert r.tier == RED


def test_forbidden_path_blocks(policy):
    r = score(mk(), policy, diff(policy, "tools/foreman/policy.yaml", "tests/t.py"), OK)
    assert r.tier == BLOCKED


def test_huge_diff_is_red(policy):
    r = score(mk(ct="tests_only"), policy, diff(policy, "app/x.py", "tests/t.py", lines=1600), OK)
    assert r.tier == RED


def test_huge_test_only_diff_is_discounted(policy):
    # 5000 test lines weigh 1250 -> under the hard limit, +4 size points -> yellow, not red
    r = score(mk(ct="tests_only"), policy, diff(policy, "tests/t.py", lines=5000), OK)
    assert r.tier == "yellow"


def test_retries_add_points(policy):
    base = score(mk(), policy, diff(policy, "app/x.py", "tests/t.py"), OK, attempts=1)
    retried = score(mk(), policy, diff(policy, "app/x.py", "tests/t.py"), OK, attempts=2)
    assert retried.score == base.score + 1
