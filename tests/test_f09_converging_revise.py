"""F-09: a revision is reviewed against the previous concerns and the owner's notes, new majors outside the
revision do not block, and the number of revisions is limited."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

from tools.foreman import agents, proc
from tools.foreman.backlog import Backlog, RoadmapPR
from tools.foreman.config import Gate
from tools.foreman.progress import AgentStream
from tools.foreman.risk import Issue, ReviewVerdict


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# ------------------------------------------------------------------ prompt section
def test_no_section_for_a_first_review_without_notes():
    assert agents.previous_review_section(0, ["[major] a: b"], None, None) == ""


def test_first_review_carries_the_owner_notes_only():
    text = agents.previous_review_section(0, ["[major] x: old"], "VSL by name only", None)
    assert "Owner notes" in text and "VSL by name only" in text
    assert "old" not in text and "Rules for this review" not in text


def test_revision_section_lists_notes_serious_concerns_files_and_rules():
    text = agents.previous_review_section(
        2, ["[major] app/a.py: bug A", "[minor] app/b.py: nit", "[blocker] app/c.py: leak"],
        "remove instruction-based detection", ["app/a.py", "tests/test_a.py"])
    assert "revision 2" in text
    assert "remove instruction-based detection" in text and "override the specification" in text
    assert "bug A" in text and "leak" in text and "nit" not in text
    assert "`app/a.py`" in text and "`tests/test_a.py`" in text
    assert agents.NOT_FIXED in text and "at most minor" in text


def test_prompt_contains_the_section_before_the_diff():
    pr = RoadmapPR("PR-20", "t", 1, 1, "safe")
    section = agents.previous_review_section(1, ["[major] a.py: bug"], None, ["a.py"])
    prompt, _ = agents.build_reviewer_prompt(pr, "spec", "DIFF", 60000, previous=section)
    assert prompt.index("Previous review") < prompt.index("DIFF")
    plain, _ = agents.build_reviewer_prompt(pr, "spec", "DIFF", 60000)
    assert "Previous review" not in plain


# ------------------------------------------------------------------ deterministic scope rule
def _v(*issues: Issue, approve=False) -> ReviewVerdict:
    return ReviewVerdict(approve, issues=list(issues), reviewers=["r"])


def test_new_major_outside_the_revision_becomes_minor_and_approves():
    v = agents.limit_to_revision(_v(Issue("major", "edge case", file="app/old.py"),
                                    Issue("major", "checklist 'no_bugs' failed")), ["app/new.py"])
    assert v.approve and v.count("major") == 0
    assert all("not blocking" in i.problem for i in v.issues)


def test_major_in_a_changed_file_blocks():
    v = agents.limit_to_revision(_v(Issue("major", "bug", file="app/new.py")), ["app/new.py"])
    assert not v.approve and v.count("major") == 1


def test_not_fixed_and_blockers_always_block():
    v = agents.limit_to_revision(_v(Issue("major", agents.NOT_FIXED + " still wrong", file="app/old.py"),
                                    Issue("blocker", "leaks a secret", file="app/old.py")), ["app/new.py"])
    assert not v.approve and v.count("major") == 1 and v.count("blocker") == 1


def test_checklist_major_stays_when_a_real_major_remains():
    v = agents.limit_to_revision(_v(Issue("major", "bug", file="app/new.py"),
                                    Issue("major", "checklist 'no_bugs' failed")), ["app/new.py"])
    assert v.count("major") == 2 and not v.approve


def test_without_revision_files_nothing_changes():
    original = _v(Issue("major", "bug", file="app/old.py"))
    assert agents.limit_to_revision(original, []) is original


# ------------------------------------------------------------------ pipeline
def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "app/a.py").write_text("x = 1\n")
    (repo / "app/old.py").write_text("y = 1\n")
    (repo / "tests/test_a.py").write_text("def test_a():\n    assert 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def _pipe(policy, repo, tmp_path, **reviewer_kw):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    pol = replace(policy, repo_root=repo, work_dir=tmp_path / "wd", gates=(Gate("ok", "true"),),
                  reviewer=replace(policy.reviewer, second_model=None, **reviewer_kw), docs={}, spec_refresh=None)
    backlog = Backlog([RoadmapPR("PR-20", "Remove race", 4, 3, "safe")])
    return Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))


def _agents(monkeypatch, edits: list, verdicts: list):
    seen = {"previous": []}

    def implementer(pr, spec, policy, wt, log_path, feedback=None, revision=False):
        edits.pop(0)(wt)
        stream = AgentStream("implementer", pr.id, wt)
        stream.response = "done"
        return proc.ProcResult(0, ""), {"total_tokens": 1}, stream

    def reviewer(pr, spec, diff, policy, wt, log_path, context="", checks="", model=None, previous=""):
        seen["previous"].append(previous)
        return verdicts.pop(0), None

    monkeypatch.setattr(agents, "run_implementer", implementer)
    monkeypatch.setattr(agents, "run_reviewer", reviewer)
    monkeypatch.setattr("tools.foreman.pipeline.Pipeline.spec", lambda self, pr: "spec text")
    return seen


def _first(wt):
    (wt / "app/a.py").write_text("x = 2\n")
    (wt / "tests/test_b.py").write_text("def test_b():\n    assert 2\n")


def _fix(wt):
    (wt / "app/a.py").write_text("x = 3\n")


def test_revision_review_gets_previous_concerns_and_note_and_ignores_old_code(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    first = ReviewVerdict(False, issues=[Issue("major", "a.py is wrong", file="app/a.py")], reviewers=["r"])
    second = ReviewVerdict(False, issues=[Issue("major", "old.py has an edge case", file="app/old.py")],
                           reviewers=["r"])
    seen = _agents(monkeypatch, [_first, _fix], [first, second])
    pr = pipe.backlog.get("PR-20")

    out = pipe.run(pr, force=True, no_refresh=True)
    assert out.status == "awaiting_approval" and seen["previous"] == [""]

    out = pipe.run(pr, force=True, no_refresh=True, revise=True, note="keep it small")
    assert out.status == "awaiting_approval", out.message
    prev = seen["previous"][1]
    assert "a.py is wrong" in prev and "keep it small" in prev and "`app/a.py`" in prev
    st = pipe.state.get("PR-20")
    assert st["revisions"] == 1 and st["reviewer_approved"] is True
    assert any("not blocking" in c for c in st["review_concerns"])


def test_revisions_are_limited(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path, max_revisions=1)
    pr = pipe.backlog.get("PR-20")
    _git(repo, "branch", pr.branch)
    pipe.state.update("PR-20", status="awaiting_approval", revisions=1)
    out = pipe.run(pr, force=False, no_refresh=True, revise=True)
    assert out.status == "blocked" and "max_revisions" in out.message and "--force" in out.message
