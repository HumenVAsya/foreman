"""Improvement cycles (docs/foreman/F-04-cycles.md): plan files, approval rules, selection, amend, close."""

import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tools.foreman import cycles, drift
from tools.foreman.backlog import Backlog
from tools.foreman.config import load_policy

ROADMAP = {"prs": [
    {"id": "PR-01", "title": "a", "impact": 4, "effort": 1, "change_type": "safe"},
    {"id": "PR-02", "title": "b", "impact": 3, "effort": 1, "change_type": "safe"},
    {"id": "PR-03", "title": "c", "impact": 5, "effort": 1, "change_type": "safe"},
    {"id": "PR-04", "title": "hotfix", "impact": 2, "effort": 1, "change_type": "safe", "urgent": True},
    {"id": "PR-05", "title": "done", "impact": 2, "effort": 1, "change_type": "safe"},
]}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "dev"
    (r / "docs").mkdir(parents=True)
    (r / "docs" / "roadmap.yaml").write_text(yaml.safe_dump(ROADMAP, sort_keys=False))
    (r / "docs" / "R.md").write_text("")
    (r / "foreman.yaml").write_text(yaml.safe_dump({"base_branch": "main", "roadmap_yaml": "docs/roadmap.yaml",
                                                     "roadmap_md": "docs/R.md", "drift": {}}))
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "PR-05: done\n\nForeman-PR: PR-05")
    return r


def _ctx(repo):
    policy = load_policy(repo)
    return policy, Backlog.load(policy.roadmap_yaml)


def _plan(repo, cid="2026-11-C1", **meta):
    cycles.new(load_policy(repo), cid)
    path = repo / "docs" / "cycles" / cid / "plan.md"
    c = cycles.load(path)
    c.meta.update({"goals": [{"id": "G1", "text": "t", "measure": "m"}], "prs": [{"id": "PR-01", "goal": "G1"}],
                   **meta})
    c.save()
    return path


def test_no_cycles_means_old_behaviour(repo):
    policy, backlog = _ctx(repo)
    ready = backlog.ready({})
    assert cycles.filter_ready(policy, ready) == (ready, "")


def test_new_scaffolds_and_rejects_bad_or_existing_ids(repo):
    policy, _ = _ctx(repo)
    d = cycles.new(policy, "2026-12-C2")
    assert (d / "plan.md").exists() and (d / "analysis.md").exists()
    assert cycles.load(d / "plan.md").status == "draft"
    with pytest.raises(cycles.CycleError, match="already exists"):
        cycles.new(policy, "2026-12-C2")
    with pytest.raises(cycles.CycleError, match="look like"):
        cycles.new(policy, "december")


def test_only_urgent_prs_run_without_an_approved_cycle(repo):
    policy, backlog = _ctx(repo)
    _plan(repo)
    picked, note = cycles.filter_ready(policy, backlog.ready({}))
    assert [p.id for p in picked] == ["PR-04"] and "no approved cycle" in note


@pytest.mark.parametrize("meta,error", [
    ({"goals": []}, "no goals"),
    ({"goals": [{"id": "G1", "text": "t", "measure": ""}]}, "measure"),
    ({"goals": [{"id": f"G{i}", "text": "t", "measure": "m"} for i in range(4)]}, "1-3"),
    ({"prs": [{"id": "PR-99", "goal": "G1"}]}, "not in roadmap"),
    ({"prs": [{"id": "PR-05", "goal": "G1"}]}, "already merged"),
    ({"prs": [{"id": "PR-01", "goal": "G7"}]}, "goal 'G7'"),
    ({"to_specify": [{"name": "trace", "goal": "G1"}]}, "to_specify"),
    ({"max_prs": 1, "prs": [{"id": "PR-01", "goal": "G1"}, {"id": "PR-02", "goal": "G1"}]}, "max_prs"),
])
def test_approve_refuses_plans_foreman_cannot_execute(repo, meta, error):
    policy, backlog = _ctx(repo)
    _plan(repo, **meta)
    with pytest.raises(cycles.CycleError, match=error):
        cycles.approve(policy, backlog, {"PR-05"}, None)


def test_approve_freezes_and_restricts_selection(repo):
    policy, backlog = _ctx(repo)
    _plan(repo, prs=[{"id": "PR-01", "goal": "G1"}, {"id": "PR-02", "goal": "G1"}])
    c = cycles.approve(policy, backlog, {"PR-05"}, None, today=date(2026, 11, 25))
    assert c.status == "approved" and c.deadline == date(2026, 12, 9)
    picked, note = cycles.filter_ready(policy, backlog.ready({"PR-05": datetime.now(timezone.utc)}))
    assert [p.id for p in picked] == ["PR-04", "PR-01", "PR-02"]  # urgent first, then by priority
    assert "1 ready PR(s) outside the cycle" in note               # PR-03 waits
    with pytest.raises(cycles.CycleError, match="only a draft"):
        cycles.approve(policy, backlog, set(), None)


def test_second_approval_needs_the_first_cycle_closed(repo):
    policy, backlog = _ctx(repo)
    _plan(repo)
    cycles.approve(policy, backlog, set(), "2026-11-C1")
    _plan(repo, cid="2026-12-C2", prs=[{"id": "PR-02", "goal": "G1"}])
    with pytest.raises(cycles.CycleError, match="close it first"):
        cycles.approve(policy, backlog, set(), "2026-12-C2")


def test_amend_needs_a_reason_and_keeps_the_size(repo):
    policy, backlog = _ctx(repo)
    _plan(repo, max_prs=2, prs=[{"id": "PR-01", "goal": "G1"}, {"id": "PR-02", "goal": "G1"}])
    with pytest.raises(cycles.CycleError, match="edit the draft"):
        cycles.amend(policy, backlog, None, ["PR-03"], [], None, "x")   # draft: edit the file instead
    cycles.approve(policy, backlog, set(), None)
    with pytest.raises(cycles.CycleError, match="reason"):
        cycles.amend(policy, backlog, None, ["PR-03"], ["PR-02"], None, " ")
    with pytest.raises(cycles.CycleError, match="has to go out"):
        cycles.amend(policy, backlog, None, ["PR-03"], [], None, "found a bug")
    c = cycles.amend(policy, backlog, None, ["PR-03"], ["PR-02"], None, "PR-03 blocks users",
                     today=date(2026, 11, 26))
    assert c.pr_ids == ["PR-01", "PR-03"]
    assert c.meta["amendments"] == [{"date": "2026-11-26", "add": ["PR-03"], "remove": ["PR-02"],
                                     "reason": "PR-03 blocks users"}]


def test_close_reason_and_retro(repo):
    policy, backlog = _ctx(repo)
    _plan(repo, prs=[{"id": "PR-01", "goal": "G1"}, {"id": "PR-02", "goal": "G1"}])
    c = cycles.approve(policy, backlog, set(), None, today=date(2026, 11, 25))
    assert cycles.close_reason(c, {"PR-01": "deployed"}, date(2026, 11, 26)) is None
    assert "deployed" in cycles.close_reason(c, {"PR-01": "deployed", "PR-02": "deployed"}, date(2026, 11, 26))
    assert "deadline" in cycles.close_reason(c, {}, date(2026, 12, 10))
    c = cycles.close(policy, None, {"PR-01": "deployed", "PR-02": "merged"}, {"red": 0, "warn": 1, "info": 2},
                     today=date(2026, 12, 1))
    assert c.status == "closed" and c.meta["closed"] == "2026-12-01"
    retro = (c.dir / "retro.md").read_text()
    assert "| PR-01 | G1 | deployed |" in retro and "- PR-02" in retro and "1 warn" in retro
    with pytest.raises(cycles.CycleError, match="only an approved"):
        cycles.close(policy, None, {}, {})


def test_invalid_plan_is_a_clear_error(repo):
    policy, _ = _ctx(repo)
    path = _plan(repo)
    path.write_text("---\ngoals:\n  - text: a: b\n---\n")
    with pytest.raises(cycles.CycleError, match="invalid YAML"):
        cycles.all_cycles(policy)
    path.write_text("no front matter")
    with pytest.raises(cycles.CycleError, match="front matter"):
        cycles.all_cycles(policy)


def test_status_and_analysis_input(repo):
    policy, backlog = _ctx(repo)
    _plan(repo, to_specify=[{"name": "trace", "goal": "G1", "why": "evidence"}])
    (repo / "docs" / "inbox.md").write_text("- an idea\n")
    (repo / "docs" / "decisions").mkdir()
    (repo / "docs" / "decisions" / "0001-x.md").write_text("# 0001: do x\n")
    c = cycles.get(policy, None)
    text = cycles.render_status(c, {"PR-01": "merged"}, date(2026, 11, 25))
    assert "[draft]" in text and "PR-01    merged" in text and "trace (G1): evidence" in text
    out = cycles.analysis_input(policy, c, "drift text", "status text")
    body = out.read_text()
    assert "drift text" in body and "- an idea" in body and "0001: do x" in body


def test_drift_reports_cycle_state(repo):
    policy, backlog = _ctx(repo)
    _plan(repo)
    later = datetime.now(timezone.utc) + timedelta(days=30)
    r = drift.run(policy, backlog, checks=(drift.check_cycle,))
    assert "cycle:none-approved" in {f.id for f in r.findings}
    cycles.approve(policy, backlog, set(), None)
    r = drift.run(policy, backlog, now=later, checks=(drift.check_cycle,))
    assert "cycle:overdue:2026-11-C1" in {f.id for f in r.findings if f.severity == "warn"}
    (repo / "docs" / "cycles" / "2026-11-C1" / "plan.md").write_text("broken")
    r = drift.run(policy, backlog, checks=(drift.check_cycle,))
    assert "cycle:invalid" in {f.id for f in r.findings if f.severity == "red"}


def test_repository_first_cycle_can_be_approved(policy, backlog):
    from tools.foreman import gitops

    c = cycles.get(policy, "2026-11-C1")
    if c.status != "draft":
        pytest.skip(f"2026-11-C1 is {c.status}")
    assert cycles.validate(c, backlog, set(gitops.merged_prs(policy.repo_root, policy.base_branch))) == []


def test_one_foreman_process_per_repository(tmp_path):
    from tools.foreman.state import AlreadyRunning, run_lock

    with run_lock(tmp_path):
        with pytest.raises(AlreadyRunning, match="another foreman process"):
            with run_lock(tmp_path):
                pass
    with run_lock(tmp_path):  # released after the first one ends
        pass
