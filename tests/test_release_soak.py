"""Soak time counts from the first release tag that shipped the dependencies (policy soak_from: release)."""

import subprocess
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools.foreman import gitops
from tools.foreman.backlog import Backlog, RoadmapPR


def _git(cwd: Path, *args: str, env=None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    return repo


def _commit(repo: Path, msg: str) -> str:
    (repo / f"f{len(list(repo.iterdir()))}").write_text(msg)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


def test_released_prs_uses_earliest_tag_containing_the_merge(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, "base")
    _commit(repo, "PR-09: shadow\n\nDebt-PR: PR-09")
    _git(repo, "tag", "-a", "rel-2026-11-20-1", "-m", "r1")
    _commit(repo, "PR-10: flag\n\nDebt-PR: PR-10")
    assert set(gitops.released_prs(repo, "main")) == {"PR-09"}
    _git(repo, "tag", "-a", "rel-2026-11-21-1", "-m", "r2")
    rel = gitops.released_prs(repo, "main")
    assert set(rel) == {"PR-09", "PR-10"} and rel["PR-09"] <= rel["PR-10"]
    assert gitops.released_prs(repo, "main", "nomatch-*") == {}


def test_blockers_wait_for_release_then_soak():
    a = RoadmapPR(id="PR-09", title="shadow", impact=5, effort=2, change_type="shadow")
    b = RoadmapPR(id="PR-09b", title="enforce", impact=5, effort=1, change_type="enforce",
               depends_on=("PR-09",), soak_days=7)
    bl = Backlog([a, b])
    now = datetime(2026, 11, 28, tzinfo=timezone.utc)
    merged = {"PR-09": now - timedelta(days=10)}

    # merge mode (old behaviour): 10 days since merge -> ready
    assert bl.blockers(b, merged, now) == []
    # release mode, never released -> waits for a release, whatever the merge date
    r = bl.blockers(b, merged, now, released={})
    assert len(r) == 1 and "release containing PR-09" in r[0]
    # released 3 days ago -> soak continues
    r = bl.blockers(b, merged, now, released={"PR-09": now - timedelta(days=3)})
    assert r and "after release of deps" in r[0]
    # released 8 days ago -> ready
    assert bl.blockers(b, merged, now, released={"PR-09": now - timedelta(days=8)}) == []
    assert [p.id for p in bl.ready(merged, now, released={})] == []


def test_policy_counts_soak_from_release(policy):
    assert policy.soak_from == "release" and policy.release_tag_pattern == "rel-*"


def test_pipeline_released_respects_policy(policy, backlog, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    repo = _repo(tmp_path)
    _commit(repo, "PR-00: x\n\nDebt-PR: PR-00")
    pipe = Pipeline(replace(policy, repo_root=repo, work_dir=tmp_path / "wd"), backlog, State(tmp_path / "s.json"))
    assert pipe.released() == {}
    pipe.policy = replace(pipe.policy, soak_from="merge")
    assert pipe.released() is None
