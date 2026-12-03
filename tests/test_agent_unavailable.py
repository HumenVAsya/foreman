"""v0.3.1: when agy refuses before doing anything (unknown model, auth, quota), foreman stops at once and says why,
instead of three empty attempts reported as 'gates failed'."""
import json
import subprocess
from pathlib import Path

import yaml

from foreman import agents, proc, spec_refresh, speccheck
from foreman.backlog import Backlog
from foreman.config import load_policy
from foreman.pipeline import Pipeline
from foreman.progress import AgentStream
from foreman.state import State

ERR = "invalid model selection: model gemini-4-neon-high is not recognized as a known model"
RESULT = {"event": "result", "result": {"status": "ERROR", "response": "", "error": ERR,
                                        "usage": {"total_tokens": 0}}}


def test_stream_marks_an_agent_that_never_started(tmp_path):
    s = AgentStream("implementer", "PR-1", tmp_path, verbose=False)
    s.on_line(json.dumps(RESULT))
    assert s.unavailable and s.error == ERR
    worked = AgentStream("implementer", "PR-1", tmp_path, verbose=False)
    worked.on_line(json.dumps({"event": "result", "result": {"status": "ERROR", "error": "crashed later",
                                                              "usage": {"total_tokens": 900}}}))
    assert not worked.unavailable  # it did work before failing: a retry may help


def test_refresher_and_critic_report_the_agy_error():
    env = {"status": "ERROR", "error": ERR}
    r = spec_refresh.parse(env)
    assert r.status == "unavailable" and "not recognized" in r.changes[0]
    verdict, summary, issues = speccheck.parse_critic(env)
    assert verdict == "unavailable" and "not recognized" in summary and issues == []


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    files = {
        "foreman.yaml": yaml.safe_dump({"base_branch": "main", "roadmap_md": "docs/R.md", "gates": []}),
        ".gitignore": ".foreman/\n",
        "docs/roadmap.yaml": yaml.safe_dump({"prs": [{"id": "PR-01", "title": "x", "impact": 1, "effort": 1,
                                                       "change_type": "safe"}]}),
        "docs/R.md": "## PR-01: x\n\n**Why.** y\n",
        "a.py": "x = 1\n",
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    run("add", "-A")
    run("commit", "-qm", "base")
    return repo


def test_run_stops_after_one_attempt_and_removes_the_empty_branch(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = []

    def fake_implementer(pr, spec, policy, wt, log_path, feedback=None, revision=False):
        calls.append(1)
        s = AgentStream("implementer", pr.id, wt, verbose=False)
        s.on_line(json.dumps(RESULT))
        return proc.ProcResult(1, json.dumps(RESULT), False, 0.1), None, s

    monkeypatch.setattr(agents, "run_implementer", fake_implementer)
    policy = load_policy(repo)
    p = Pipeline(policy, Backlog.load(policy.roadmap_yaml), State(tmp_path / "state.json"))
    out = p.run(p.backlog.get("PR-01"))
    assert out.status == "failed" and len(calls) == 1
    assert "could not start" in out.message and "not recognized" in out.message
    assert "gates failed" not in out.message
    branches = subprocess.run(["git", "branch", "--list", "foreman/*"], cwd=repo, capture_output=True,
                              text=True).stdout
    assert branches.strip() == ""
    assert p.state.get("PR-01")["reason"] == "agent unavailable"
