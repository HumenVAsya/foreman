"""Generated docs: status blocks, change notes, the docs commit at merge time, trailers (current + legacy)."""

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tools.foreman import docs_status, gitops
from tools.foreman.backlog import Backlog, RoadmapPR

ROADMAP_MD = """# Roadmap

## Status

<!-- foreman:status:prs:begin -->
<!-- foreman:status:prs:end -->

## PR-05: Fix health
spec
"""

AUDIT_MD = """# Audit

<!-- foreman:status:issues:begin -->
<!-- foreman:status:issues:end -->

| Code | Where |
|---|---|
| **R8** | health |
| **R4** | status |
| **R5** | retries |
| **R6** | tracker |
| **M1** | secrets |
| **A4** | nobody |
"""


def mini_backlog() -> Backlog:
    return Backlog([
        RoadmapPR("PR-00", "Safety net", 3, 1, "tests_only", closes=("M10",)),
        RoadmapPR("PR-05", "Fix health", 3, 1, "safe", closes=("R8",), depends_on=("PR-00",)),
        RoadmapPR("PR-09", "Honest status", 5, 2, "shadow", closes=("R4",), depends_on=("PR-00",)),
        RoadmapPR("PR-09b", "Strict status", 5, 1, "enforce", closes=("R4",), depends_on=("PR-09",),
                  soak_days=7, manual_only=True, spec="PR-09"),
        RoadmapPR("PR-10", "Retries", 4, 2, "flag", closes=("R5",), depends_on=("PR-09",),
                  dormant="TICKET_RETRY_ENABLED=false"),
        RoadmapPR("PR-07", "Single tracker", 4, 2, "flag", closes=("R6",), depends_on=("PR-00",)),
        RoadmapPR("PR-12", "Secrets", 5, 2, "breaking_config", closes=("M1",), depends_on=("PR-05", "PR-10"),
                  manual_only=True),
    ])


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# ------------------------------------------------------------------ rendering
def test_pr_status_covers_every_state():
    b = mini_backlog()
    body = docs_status.render_prs(b, {"PR-00", "PR-09", "PR-10", "PR-07"})
    row = {line.split("|")[1].strip(): line for line in body.splitlines() if line.startswith("| PR-")}
    assert "4 of 7 roadmap PRs merged" in body
    assert "✅ merged" in row["PR-00"] and "shadow" not in row["PR-00"]
    assert "shadow mode until PR-09b" in row["PR-09"]
    assert "off by default (`TICKET_RETRY_ENABLED=false`); no roadmap PR switches it on" in row["PR-10"]
    assert row["PR-07"].rstrip(" |").endswith("✅ merged")  # a flag PR is not "off" unless roadmap.yaml says so
    assert "🟦 ready" in row["PR-05"]
    assert "⏳ after 7 d soak of PR-09" in row["PR-09b"] and "manual only" in row["PR-09b"]
    assert "⬜ waits for PR-05" in row["PR-12"]
    # rows follow roadmap.yaml order, not dependency order
    assert [line.split("|")[1].strip() for line in body.splitlines() if line.startswith("| PR-")] == \
        ["PR-00", "PR-05", "PR-09", "PR-09b", "PR-10", "PR-07", "PR-12"]


def test_status_has_no_volatile_data():
    body = docs_status.render_prs(mini_backlog(), {"PR-00"})
    assert "rel-" not in body and "20" not in body.split("\n", 1)[1]  # no tags, no dates


def test_issue_status():
    b = mini_backlog()
    codes = docs_status.issue_codes(AUDIT_MD)
    assert codes == ["R8", "R4", "R5", "R6", "M1", "A4"]
    body = docs_status.render_issues(b, {"PR-00", "PR-05", "PR-09", "PR-10", "PR-07"}, codes)
    assert "| R5 | PR-10 ✅ | 🟡 fixed, but off by default: `TICKET_RETRY_ENABLED=false` (PR-10) |" in body
    assert "| R6 | PR-07 ✅ | ✅ fixed |" in body
    assert "| R8 | PR-05 ✅ | ✅ fixed |" in body
    assert "fixed in shadow mode; enforce in PR-09b" in body
    assert "| M1 | PR-12 | ⬜ open |" in body
    assert "| A4 | — | ⚪ not planned in the roadmap |" in body


def test_replace_block_requires_exactly_one_block():
    with pytest.raises(ValueError):
        docs_status.replace_block("no markers here", "prs", "x")
    twice = ROADMAP_MD + ROADMAP_MD
    with pytest.raises(ValueError):
        docs_status.replace_block(twice, "prs", "x")
    out = docs_status.replace_block(ROADMAP_MD, "prs", "BODY")
    assert "begin -->\nBODY\n<!-- foreman:status:prs:end" in out and out.endswith("spec\n")


def test_change_note():
    pr = mini_backlog().get("PR-09")
    note = docs_status.change_note(pr, risk="red (9)", approved="human", summary="Adds TicketResult.",
                                   implementer_summary="Wrote result.json", concerns=["minor: naming"],
                                   files=[("app/x.py", 10, 2)], added=["app/x.py"])
    assert note.startswith("# PR-09: Honest status")
    assert "shadow mode" in note and "Adds TicketResult." in note and "Wrote result.json" in note
    assert "`app/x.py` +10 −2" in note and "minor: naming" in note
    flag = docs_status.change_note(mini_backlog().get("PR-10"), risk=None, approved=None)
    assert "off by default (`TICKET_RETRY_ENABLED=false`)" in flag
    assert "[!NOTE]" not in docs_status.change_note(mini_backlog().get("PR-07"), risk=None, approved=None)


def test_clean_agent_text_turns_worktree_links_into_repo_paths():
    raw = ("Files changed\n- [ticket_state.py](file:///Users/admin/automation/.foreman/worktrees/PR-07/app/workers/"
           "ticket_state.py): helpers\n- see /Users/admin/automation/.foreman/worktrees/PR-07/run_ticket.py too")
    out = docs_status.clean_agent_text(raw)
    assert "- `app/workers/ticket_state.py`: helpers" in out and "see run_ticket.py too" in out
    assert "file://" not in out and "worktrees" not in out


# ------------------------------------------------------------------ trailers
def test_merged_prs_reads_current_and_legacy_trailers(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    for i, trailer in enumerate(("Debt-PR: PR-00", "Foreman-PR: PR-05", "Foreman-Docs: PR-05")):
        (repo / f"{i}.txt").write_text("x")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", f"c{i}\n\n{trailer}")
    assert set(gitops.merged_prs(repo, "main")) == {"PR-00", "PR-05"}
    assert gitops.trailer("PR") == "Foreman-PR"
    assert gitops.pr_ids_in("x\n\nDebt-PR: PR-01\n") == ["PR-01"]


# ------------------------------------------------------------------ pipeline integration
def _docs_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "docs/ROADMAP.md").write_text(ROADMAP_MD)
    (repo / "docs/AUDIT.md").write_text(AUDIT_MD)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base\n\nForeman-PR: PR-00")
    return repo


def _pipe(policy, repo, tmp_path, docs=None):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    docs = docs if docs is not None else {
        "status": [{"file": "docs/ROADMAP.md", "block": "prs"}, {"file": "docs/AUDIT.md", "block": "issues"}],
        "changes_dir": "docs/changes",
    }
    pol = replace(policy, repo_root=repo, work_dir=tmp_path / "wd", docs=docs, spec_refresh=None)
    return Pipeline(pol, mini_backlog(), State(tmp_path / "wd" / "state.json"))


def _branch_with_work(repo: Path, pipe, pr_id="PR-05"):
    pr = pipe.backlog.get(pr_id)
    _git(repo, "checkout", "-qb", pr.branch)
    (repo / "app.py").write_text("ok = True\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"{pr_id}: work\n\nReviewed fine.\n\nForeman-PR: {pr_id}\nForeman-Risk: green (1)")
    _git(repo, "checkout", "-q", "main")
    base = _git(repo, "rev-parse", "main~0")
    pipe.state.update(pr_id, risk="green", score=1, base=_git(repo, "merge-base", "main", pr.branch),
                      review_summary="Health check is awaited now.", implementer_summary="Added await.",
                      review_concerns=["minor: log message wording"])
    return pr, base


def test_approve_commits_docs_and_change_note(policy, tmp_path):
    repo = _docs_repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    pr, _ = _branch_with_work(repo, pipe)

    out = pipe.approve(pr)
    assert out.status == "merged", out.message

    msg = _git(repo, "log", "-1", "--format=%B")
    assert msg.startswith("PR-05: work") and "Foreman-PR: PR-05" in msg and "Foreman-Approved: human" in msg
    assert "Foreman-Docs" not in msg  # squash keeps the work commit's message only
    note = (repo / "docs/changes/PR-05.md").read_text()
    assert "Health check is awaited now." in note and "Added await." in note and "`app.py`" in note
    assert "**Approved:** human" in note and "log message wording" in note
    assert "| PR-05 | Fix health | safe | ✅ merged |" in (repo / "docs/ROADMAP.md").read_text()
    assert "| R8 | PR-05 ✅ | ✅ fixed |" in (repo / "docs/AUDIT.md").read_text()
    # main is self-consistent: CI's `foreman docs --check` passes
    assert docs_status.sync(pipe.policy, pipe.backlog, ref="HEAD", check=True) == []


def test_docs_commit_is_replaced_not_stacked_and_dropped_on_revise(policy, tmp_path):
    repo = _docs_repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    pr, _ = _branch_with_work(repo, pipe)
    wt = pipe.worktree_path(pr)
    gitops.add_worktree(repo, wt, pr.branch, "main")

    assert pipe.write_docs(pr, wt, approved=None)
    assert pipe.write_docs(pr, wt, approved="human")  # rewritten in place, e.g. approve after --push
    assert _git(wt, "rev-list", "--count", "main..HEAD") == "2"  # work + one docs commit
    assert pipe.work_message(pr).startswith("PR-05: work")
    assert "**Approved:** human" in (wt / "docs/changes/PR-05.md").read_text()

    assert pipe.drop_docs_commit(wt)
    assert _git(wt, "log", "-1", "--format=%s") == "PR-05: work"
    assert not (wt / "docs/changes/PR-05.md").exists()
    assert pipe.drop_docs_commit(wt) is False


def test_broken_docs_config_never_blocks_the_merge(policy, tmp_path):
    repo = _docs_repo(tmp_path)
    (repo / "docs/ROADMAP.md").write_text("markers removed\n")
    _git(repo, "commit", "-qam", "oops")
    pipe = _pipe(policy, repo, tmp_path)
    pr, _ = _branch_with_work(repo, pipe)

    out = pipe.approve(pr, auto=True, tier="green")
    assert out.status == "merged", out.message
    assert not (repo / "docs/changes/PR-05.md").exists()
    assert "Foreman-Approved: auto (green)" in _git(repo, "log", "-1", "--format=%B")


def test_no_docs_config_means_no_docs_commit(policy, tmp_path):
    repo = _docs_repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path, docs={})
    pr, _ = _branch_with_work(repo, pipe)
    wt = pipe.worktree_path(pr)
    gitops.add_worktree(repo, wt, pr.branch, "main")
    assert pipe.write_docs(pr, wt, approved="human") is False
    assert _git(wt, "rev-list", "--count", "main..HEAD") == "1"


def test_project_config_declares_status_blocks(policy):
    kinds = {(b.file.name, b.kind) for b in docs_status.blocks(policy)}
    assert ("TECH_DEBT_ROADMAP.md", "prs") in kinds and ("TECH_DEBT.md", "issues") in kinds
    assert "docs/changes/*" in policy.forbidden_paths and "foreman.yaml" in policy.forbidden_paths
