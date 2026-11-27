"""F-08: the reviewer sees the whole diff (in parts), and approve merges only what was checked."""

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tools.foreman import agents, gitops
from tools.foreman.config import Gate
from tools.foreman.diffstat import analyze
from tools.foreman.risk import GREEN, Issue, ReviewVerdict, RiskResult


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _diff(path: str, n: int, prefix: str) -> str:
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1,{n} @@\n"
            + "".join(f"+{prefix}{i} = {i}\n" for i in range(n)))


def _small_limits(policy, **kw):
    r = replace(policy.reviewer, max_diff_chars=5000, max_file_diff_chars=2000, max_review_parts=6, **kw)
    return replace(policy, reviewer=r)


# ------------------------------------------------------------------ review_chunks
def test_small_diff_is_one_part_without_header(policy):
    parts, incomplete = agents.review_chunks(_diff("app/a.py", 5, "a"), _small_limits(policy))
    assert incomplete is None and len(parts) == 1
    assert "REVIEW PART" not in parts[0] and "+a4 = 4" in parts[0]


def test_large_diff_is_reviewed_in_full_parts_that_fit_the_prompt(policy):
    pol = _small_limits(policy)
    diff = _diff("app/a.py", 300, "a") + _diff("app/b.py", 300, "b") + _diff("app/c.py", 40, "c")
    parts, incomplete = agents.review_chunks(diff, pol)
    shown = "".join(parts)

    assert incomplete is None and len(parts) > 1
    assert all(len(p) <= pol.reviewer.max_diff_chars for p in parts)  # never truncated by build_reviewer_prompt
    for prefix, n in (("a", 300), ("b", 300), ("c", 40)):
        assert all(f"+{prefix}{i} = {i}\n" in shown for i in range(n))
    assert parts[0].startswith(f"# REVIEW PART 1 OF {len(parts)}")
    assert "- app/c.py (+40 -0)" in parts[-1]  # every part lists every file of the PR
    assert "[part 1/" in shown  # a.py was larger than max_file_diff_chars


def test_file_without_hunk_header_is_split_not_dropped(policy):
    """A diff block without "@@" (hand-made or unusual git output) must keep every line."""
    block = "diff --git a/app/big.py b/app/big.py\n--- a/app/big.py\n+++ b/app/big.py\n" + "".join(
        f"+x{i} = {i}\n" for i in range(500))
    pieces = agents._split_file_block(block, 1500)
    shown = "".join(pieces)
    assert len(pieces) > 1 and all(f"+x{i} = {i}\n" in shown for i in range(500))
    assert all(p.startswith("diff --git a/app/big.py") for p in pieces)


def test_too_many_parts_is_an_incomplete_review(policy):
    pol = _small_limits(policy)
    pol = replace(pol, reviewer=replace(pol.reviewer, max_review_parts=1))
    parts, incomplete = agents.review_chunks(_diff("app/a.py", 300, "a") + _diff("app/b.py", 300, "b"), pol)
    assert len(parts) == 1 and incomplete and "only 1 reviewed" in incomplete


def test_build_reviewer_prompt_does_not_truncate_a_part(policy):
    pol = _small_limits(policy)
    parts, _ = agents.review_chunks(_diff("app/a.py", 300, "a") + _diff("app/b.py", 300, "b"), pol)
    from tools.foreman.backlog import RoadmapPR
    pr = RoadmapPR(id="PR-99", title="t", impact=1, effort=1, change_type="safe")
    for part in parts:
        _, truncated = agents.build_reviewer_prompt(pr, "spec", part, pol.reviewer.max_diff_chars)
        assert truncated is False


# ------------------------------------------------------------------ pipeline.review
def _pipeline(policy, backlog, tmp_path, **policy_kw):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    pol = replace(policy, work_dir=tmp_path / "wd", **policy_kw)
    return Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))


def test_every_part_is_reviewed_and_one_rejection_wins(policy, backlog, tmp_path, monkeypatch):
    from tools.foreman.pipeline import Tokens

    pol = _small_limits(policy, second_model=None)
    pipe = _pipeline(pol, backlog, tmp_path, reviewer=pol.reviewer)
    diff = _diff("app/a.py", 300, "a") + _diff("app/b.py", 300, "b")
    monkeypatch.setattr(gitops, "diff_text", lambda wt, base: diff)
    monkeypatch.setattr(agents, "build_review_context", lambda *a, **k: "")
    seen = []

    def reviewer(pr, spec, part, policy, wt, log_path, context="", checks="", model=None):
        seen.append(part)
        if "+b100 = 100\n" in part:
            return ReviewVerdict(False, issues=[Issue("major", "bug in b")], reviewers=["fake"]), None
        return ReviewVerdict(True, reviewers=["fake"]), None

    monkeypatch.setattr(agents, "run_reviewer", reviewer)
    pr = backlog.get("PR-17")
    verdict = pipe.review(pr, "spec", tmp_path, "base", analyze([], pol), RiskResult(0, GREEN, []),
                          tmp_path / "logs", Tokens())

    expected, _ = agents.review_chunks(diff, pol)
    assert seen == expected and len(seen) > 1
    assert verdict.approve is False and verdict.complete is True
    assert verdict.reviewers == ["fake"]
    assert any("bug in b" in i.text() for i in verdict.issues)


# ------------------------------------------------------------------ approve / recheck
def _repo_with_branch(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "tests").mkdir()
    (repo / "tests/test_a.py").write_text("def test_one():\n    assert 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", branch)
    (repo / "tests/test_b.py").write_text("def test_two():\n    assert 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "work")
    _git(repo, "checkout", "-q", "main")
    return repo


def test_approve_refuses_a_branch_changed_after_its_checks(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipeline(policy, backlog, tmp_path, repo_root=repo)
    pipe.state.update(pr.id, checked_sha=_git(repo, "rev-parse", pr.branch))

    _git(repo, "checkout", "-q", pr.branch)
    (repo / "tests/test_c.py").write_text("def test_three():\n    assert 3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "manual fix")
    _git(repo, "checkout", "-q", "main")

    out = pipe.approve(pr)
    assert out.status == "failed"
    assert "changed after its checks" in out.message and "--recheck" in out.message
    assert _git(repo, "log", "--oneline", "main").count("\n") == 0  # nothing merged


def test_recheck_runs_gates_and_review_without_the_implementer(policy, backlog, tmp_path, monkeypatch):
    pr = replace(backlog.get("PR-17"), verify=())
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipeline(policy, backlog, tmp_path, repo_root=repo, gates=(Gate("ok", "true"),),
                     reviewer=replace(policy.reviewer, second_model=None))

    def implementer(*a, **k):
        raise AssertionError("recheck must not start the implementer")

    monkeypatch.setattr(agents, "run_implementer", implementer)
    monkeypatch.setattr(agents, "run_reviewer", lambda *a, **k: (ReviewVerdict(True, reviewers=["fake"]), None))
    out = pipe.run(pr, force=True, no_refresh=True, recheck=True)

    assert out.status == "awaiting_approval", out.message
    assert pipe.state.get(pr.id)["checked_sha"] == _git(repo, "rev-parse", pr.branch)


def test_recheck_fails_when_gates_fail_on_the_branch(policy, backlog, tmp_path, monkeypatch):
    pr = replace(backlog.get("PR-17"), verify=())
    repo = _repo_with_branch(tmp_path, pr.branch)
    gate = Gate("no-test-b", "test ! -f tests/test_b.py")  # passes on main, fails on the branch
    pipe = _pipeline(policy, backlog, tmp_path, repo_root=repo, gates=(gate,),
                     reviewer=replace(policy.reviewer, second_model=None))
    monkeypatch.setattr(agents, "run_implementer", lambda *a, **k: pytest.fail("no implementer on recheck"))
    out = pipe.run(pr, force=True, no_refresh=True, recheck=True)
    assert out.status == "failed" and "gates fail" in out.message
