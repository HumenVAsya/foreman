from datetime import datetime, timedelta, timezone

import pytest

from tools.foreman.backlog import Backlog, BacklogError, RoadmapPR, extract_spec

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


def pr(id_, deps=(), impact=3, effort=1, soak=0, ct="safe"):
    return RoadmapPR(id=id_, title=f"t {id_}", impact=impact, effort=effort,
                  change_type=ct, depends_on=tuple(deps), soak_days=soak)


def test_real_roadmap_is_valid(backlog, policy):
    assert len(backlog) >= 30
    md = policy.roadmap_md.read_text(encoding="utf-8")
    for item in backlog:
        # every PR (or its parent spec) has a section the agent can read
        assert extract_spec(md, item.spec_id).startswith(f"## {item.spec_id}:")


def test_real_roadmap_starts_with_pr00(backlog):
    assert next(iter(backlog)).id == "PR-00"
    assert [p.id for p in backlog.ready({})] == ["PR-00"]


def test_cycle_detected():
    with pytest.raises(BacklogError, match="cycle"):
        Backlog([pr("PR-01", ["PR-02"]), pr("PR-02", ["PR-01"])])


def test_unknown_dependency():
    with pytest.raises(BacklogError, match="unknown dependency"):
        Backlog([pr("PR-01", ["PR-99"])])


def test_bad_change_type():
    with pytest.raises(BacklogError, match="change_type"):
        Backlog([pr("PR-01", ct="yolo")])


def test_ready_respects_dependencies_and_priority():
    b = Backlog([pr("PR-00"), pr("PR-01", ["PR-00"], impact=2), pr("PR-02", ["PR-00"], impact=5)])
    assert [p.id for p in b.ready({})] == ["PR-00"]
    ready = b.ready({"PR-00": NOW})
    assert [p.id for p in ready] == ["PR-02", "PR-01"]  # higher impact/effort first


def test_soak_days():
    b = Backlog([pr("PR-01"), pr("PR-01b", ["PR-01"], soak=7)])
    merged = {"PR-01": NOW - timedelta(days=3)}
    assert b.ready(merged, now=NOW) == []
    assert "soak until" in b.blockers(b.get("PR-01b"), merged, now=NOW)[0]
    assert [p.id for p in b.ready(merged, now=NOW + timedelta(days=5))] == ["PR-01b"]


def test_branch_name():
    p = RoadmapPR(id="PR-05", title="Fix /health endpoint (missing await)", impact=3, effort=1,
               change_type="safe")
    assert p.branch == "foreman/pr-05-fix-health-endpoint-missing-await"


def test_extract_spec_stops_at_next_section():
    md = "# Stage\n\n## PR-01: A\nbody a\n\n## PR-02: B\nbody b\n# Stage 2\n"
    assert extract_spec(md, "PR-01") == "## PR-01: A\nbody a"
    assert extract_spec(md, "PR-02") == "## PR-02: B\nbody b"
    with pytest.raises(BacklogError):
        extract_spec(md, "PR-03")
