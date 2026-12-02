"""F-09: approve no longer trips over its own docs commit, and a docs-only move of main needs no new check."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo_with_branch(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "app.py").write_text("x = 1\n")
    (repo / "docs").mkdir()
    (repo / "docs/inbox.md").write_text("# Inbox\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", branch)
    (repo / "app.py").write_text("x = 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "work")
    _git(repo, "checkout", "-q", "main")
    return repo


def _pipe(policy, backlog, repo: Path, tmp_path: Path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    pol = replace(policy, repo_root=repo, work_dir=tmp_path / "wd", spec_refresh=None)
    return Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))


def _commit_on_main(repo: Path, path: str, text: str, message: str) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)


def test_a_failed_approve_leaves_the_branch_as_checked(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    checked = _git(repo, "rev-parse", pr.branch)
    pipe.state.update(pr.id, checked_sha=checked)

    (repo / "app.py").write_text("dirty\n")  # uncommitted change in the main working copy
    out = pipe.approve(pr)
    assert out.status == "failed" and "uncommitted" in out.message
    assert _git(repo, "rev-parse", pr.branch) == checked  # no docs commit was left behind

    _git(repo, "checkout", "-q", "--", "app.py")
    out = pipe.approve(pr)
    assert out.status == "merged", out.message


def test_foremans_own_docs_commit_at_the_tip_does_not_block_approve(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.state.update(pr.id, checked_sha=_git(repo, "rev-parse", pr.branch))

    # what an earlier approve that failed after write_docs used to leave on the branch
    _git(repo, "checkout", "-q", pr.branch)
    _commit_on_main(repo, "docs/changes/PR-17.md", "note\n", "docs: status and change note for PR-17\n\nForeman-Docs: PR-17")
    _git(repo, "checkout", "-q", "main")

    out = pipe.approve(pr)
    assert out.status == "merged", out.message
    assert (repo / "app.py").read_text() == "x = 2\n"


def test_a_hand_made_commit_after_the_checks_still_blocks_approve(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.state.update(pr.id, checked_sha=_git(repo, "rev-parse", pr.branch))

    _git(repo, "checkout", "-q", pr.branch)
    _commit_on_main(repo, "app.py", "x = 3\n", "manual fix")
    _commit_on_main(repo, "docs/changes/PR-17.md", "note\n", "docs: status and change note for PR-17\n\nForeman-Docs: PR-17")
    _git(repo, "checkout", "-q", "main")

    out = pipe.approve(pr)
    assert out.status == "failed" and "changed after its checks" in out.message


def test_a_docs_only_move_of_main_is_rebased_without_a_new_check(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.state.update(pr.id, checked_sha=_git(repo, "rev-parse", pr.branch))

    _commit_on_main(repo, "docs/inbox.md", "# Inbox\n- new item\n", "inbox: new item")
    _commit_on_main(repo, "README.md", "readme\n", "readme")

    out = pipe.approve(pr)
    assert out.status == "merged", out.message
    assert (repo / "app.py").read_text() == "x = 2\n"
    assert "new item" in (repo / "docs/inbox.md").read_text()


def test_a_code_move_of_main_still_needs_revise(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.state.update(pr.id, checked_sha=_git(repo, "rev-parse", pr.branch))

    _commit_on_main(repo, "docs/inbox.md", "# Inbox\n- new item\n", "inbox: new item")
    _commit_on_main(repo, "lib.py", "y = 1\n", "code on main")

    out = pipe.approve(pr)
    assert out.status == "failed" and "--revise" in out.message


def test_docs_only_paths_are_configurable(policy, backlog, tmp_path):
    pr = backlog.get("PR-17")
    repo = _repo_with_branch(tmp_path, pr.branch)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    old = _git(repo, "rev-parse", "main")
    _commit_on_main(repo, "notes/today.txt", "x\n", "notes")
    assert pipe.docs_only_move(old, _git(repo, "rev-parse", "main")) is None

    pipe.policy = replace(pipe.policy, merge={**pipe.policy.merge, "docs_only_paths": ["notes/*"]})
    assert pipe.docs_only_move(old, _git(repo, "rev-parse", "main")) == ["notes/today.txt"]
