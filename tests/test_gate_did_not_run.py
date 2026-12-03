"""v0.3.2: a lint/pytest gate whose tool did not run (no network to fetch ruff, missing binary) is neither a
baseline nor a pass. 2026-12-03, PR-44: ruff could not be fetched on base, the empty result was cached, and every
existing violation on the PR became one of '126 new lint violations'."""
from pathlib import Path

import yaml

from foreman import gates
from foreman.config import load_policy

NET = "error: Failed to fetch: `https://pypi.org/simple/ruff/` … dns error"
VIOLATIONS = ["app/a.py::B008::call in default", "app/b.py::ASYNC240::pathlib in async"]


def r(name="lint", ok=False, failures=(), tail="", type_="lint", timed_out=False):
    return gates.GateResult(name, ok, timed_out, list(failures), tail, type_)


def test_did_not_run():
    assert gates.did_not_run(r(tail=NET))
    assert gates.did_not_run(r("unit-tests", type_="pytest", tail="uv: error"))
    assert not gates.did_not_run(r(failures=VIOLATIONS))           # ran, found violations
    assert not gates.did_not_run(r(ok=True))                       # ran, clean
    assert not gates.did_not_run(r(timed_out=True))                # a timeout is reported as such
    assert not gates.did_not_run(r("compile", type_="command"))    # a plain command failing is a real failure
    assert gates.not_run({"lint": r(tail=NET), "compile": r("compile", ok=True, type_="command")}) == [
        f"lint: {' '.join(NET.split())}"]


def _policy(tmp_path: Path):
    (tmp_path / "foreman.yaml").write_text(yaml.safe_dump({"base_branch": "main", "work_dir": ".foreman"}))
    return load_policy(tmp_path)


def test_a_cached_baseline_with_a_gate_that_did_not_run_is_ignored(tmp_path):
    policy = _policy(tmp_path)
    gates.save_baseline(policy, "abc", {"lint": r(tail=NET)})
    assert gates.load_baseline(policy, "abc") is None
    gates.save_baseline(policy, "def", {"lint": r(failures=VIOLATIONS)})
    assert gates.load_baseline(policy, "def")["lint"].failures == VIOLATIONS


def test_a_linter_that_did_not_run_on_the_pr_is_a_regression_not_a_pass():
    base = {"lint": r(failures=VIOLATIONS)}
    (reg,) = gates.regressions({"lint": r(tail=NET)}, base)
    assert reg.gate == "lint" and "did not run" in reg.reason
    # the same violations as on base: no regression
    assert gates.regressions({"lint": r(failures=VIOLATIONS)}, base) == []


def test_the_pipeline_never_caches_and_stops_when_base_gates_cannot_run(tmp_path, monkeypatch):
    import subprocess

    from foreman.backlog import Backlog
    from foreman.config import Gate
    from foreman.pipeline import Pipeline
    from foreman.state import State

    repo = tmp_path / "proj"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    files = {
        "foreman.yaml": yaml.safe_dump({"base_branch": "main", "roadmap_md": "docs/R.md",
                                        "gates": [{"name": "lint", "cmd": "exit 2", "type": "lint"}]}),
        ".gitignore": ".foreman/\n",
        "docs/roadmap.yaml": yaml.safe_dump({"prs": [{"id": "PR-01", "title": "x", "impact": 1, "effort": 1,
                                                       "change_type": "safe"}]}),
        "docs/R.md": "## PR-01: x\n\n**Why.** y\n",
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    run("add", "-A")
    run("commit", "-qm", "base")
    policy = load_policy(repo)
    calls = []
    monkeypatch.setattr(gates, "run_all", lambda *a, **k: calls.append(1) or {"lint": r(tail=NET)})
    p = Pipeline(policy, Backlog.load(policy.roadmap_yaml), State(tmp_path / "state.json"))
    out = p.run(p.backlog.get("PR-01"))
    assert out.status == "blocked" and "could not run on the base commit" in out.message and "dns error" in out.message
    assert len(calls) == 2  # once more before giving up
    assert not list(policy.baselines_dir.glob("*.json")) if policy.baselines_dir.exists() else True
    assert not (policy.worktrees_dir / "PR-01").exists()
