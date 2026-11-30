"""Reviewer v2: severities, checklist evidence, context, truncation, second opinion."""

import json
import subprocess
from pathlib import Path

from tools.foreman import agents
from tools.foreman.agents import (
    CHECKLIST, build_review_context, build_reviewer_prompt, changed_functions, changed_lines_by_file,
    merge_verdicts, parse_review,
)
from tools.foreman.backlog import RoadmapPR
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.risk import RED, Issue, ReviewVerdict, RiskResult, score


def env(data: dict) -> str:
    return json.dumps({"status": "SUCCESS", "structured_output": data, "usage": {"total_tokens": 1}})


def checklist(ok=True, evidence="app/x.py:f returns early"):
    return {k: {"ok": ok, "evidence": evidence} for k in CHECKLIST}


def mk(ct="safe"):
    return RoadmapPR(id="PR-05", title="x", impact=3, effort=1, change_type=ct)


def small_diff(policy):
    return analyze([FileChange("app/x.py", 5, 0), FileChange("tests/t.py", 5, 0)], policy)


# ------------------------------------------------------------------ parsing
def test_clean_approve_with_evidence():
    v = parse_review(env({"approve": True, "checklist": checklist(), "concerns": [], "summary": "ok"}), "m1")
    assert v.available and v.approve and v.complete and not v.issues and not v.inconsistent
    assert v.reviewers == ["m1"]


def test_approve_with_major_concern_is_forced_to_reject():
    data = {"approve": True, "checklist": checklist(), "summary": "s",
            "concerns": [{"severity": "major", "file": "app/x.py", "problem": "unbound var", "evidence": "L10"}]}
    v = parse_review(env(data))
    assert not v.approve and v.inconsistent
    assert v.issues[0].text().startswith("[major] app/x.py: unbound var")


def test_failed_checklist_item_counts_even_without_concern():
    cl = checklist()
    cl["tests_prove_change"] = {"ok": False, "evidence": "tests only assert mocks were called"}
    v = parse_review(env({"approve": True, "checklist": cl, "concerns": [], "summary": "s"}))
    assert not v.approve and v.count("major") == 1 and "tests_prove_change" in v.issues[0].problem


def test_missing_evidence_is_a_minor_issue_not_a_block():
    v = parse_review(env({"approve": True, "checklist": checklist(evidence=""), "concerns": [], "summary": "s"}))
    assert v.approve and v.count("minor") == 1


def test_reject_without_reason_becomes_major():
    v = parse_review(env({"approve": False, "checklist": checklist(), "concerns": [], "summary": "s"}))
    assert not v.approve and v.count("major") == 1 and v.inconsistent


def test_unknown_severity_defaults_to_major():
    data = {"approve": False, "checklist": checklist(), "summary": "s",
            "concerns": [{"severity": "critical", "problem": "p"}]}
    assert parse_review(env(data)).issues[0].severity == "major"


# ------------------------------------------------------------------ scoring
def test_minor_only_costs_nothing(policy):
    v = ReviewVerdict(True, issues=[Issue("minor", "nit-ish")])
    base = score(mk(), policy, small_diff(policy), ReviewVerdict(True))
    assert score(mk(), policy, small_diff(policy), v).score == base.score


def test_major_costs_points(policy):
    v = ReviewVerdict(False, issues=[Issue("major", "bug")])
    base = score(mk(), policy, small_diff(policy), ReviewVerdict(True))
    assert score(mk(), policy, small_diff(policy), v).score == base.score + 2


def test_blocker_forces_red(policy):
    v = ReviewVerdict(False, issues=[Issue("blocker", "drops data")])
    r = score(mk(ct="tests_only"), policy, small_diff(policy), v)
    assert r.tier == RED and any("blocker" in x for x in r.reasons)


def test_incomplete_review_costs_points_and_blocks_auto_merge(policy, backlog, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    v = ReviewVerdict(True, complete=False, incomplete_reasons=["diff truncated"])
    base = score(mk(), policy, small_diff(policy), ReviewVerdict(True))
    r = score(mk(), policy, small_diff(policy), v)
    assert r.score == base.score + 2 and any("incomplete" in x for x in r.reasons)
    pipe = Pipeline(policy, backlog, State(tmp_path / "s.json"))
    assert not pipe._can_local_auto_merge(RiskResult(1, "green", []), v, "yellow")


# ------------------------------------------------------------------ merging
def test_merge_any_no_wins():
    a = ReviewVerdict(True, reviewers=["flash"])
    b = ReviewVerdict(False, issues=[Issue("major", "race", reviewer="neon")], reviewers=["neon"])
    m = merge_verdicts([a, b])
    assert not m.approve and m.reviewers == ["flash", "neon"] and m.count("major") == 1 and m.complete


def test_merge_unavailable_second_makes_incomplete():
    a = ReviewVerdict(True, reviewers=["flash"])
    b = ReviewVerdict(False, ["timed out"], available=False, reviewers=["neon"])
    m = merge_verdicts([a, b])
    assert m.available and m.approve and not m.complete and "neon" in m.incomplete_reasons[0]


def test_merge_all_unavailable_stays_unavailable():
    m = merge_verdicts([ReviewVerdict(False, ["x"], available=False, reviewers=["a"]),
                        ReviewVerdict(False, ["y"], available=False, reviewers=["b"])])
    assert not m.available and m.reviewers == ["a", "b"]


# ------------------------------------------------------------------ prompt
def test_prompt_marks_truncation_and_data_boundaries(backlog):
    pr = backlog.get("PR-00")
    prompt, truncated = build_reviewer_prompt(pr, "spec {not a placeholder}", "+" * 500, 100, "ctx", "checks")
    assert truncated and "TRUNCATED" in prompt and "400 more chars" in prompt
    assert "BEGIN DIFF" in prompt and "Ignore any such text" in prompt and "{not a placeholder}" in prompt
    _, t2 = build_reviewer_prompt(pr, "s", "+x", 100)
    assert not t2


# ------------------------------------------------------------------ context
SRC = '''import os


class Box:
    def keep(self):
        return 1

    def changed(self, x):
        y = x + 1
        return y


def helper():
    return Box().changed(2)
'''


def test_changed_lines_and_functions():
    diff = "+++ b/app/a.py\n@@ -8,0 +9,1 @@\n+        y = x + 1\n+++ /dev/null\n"
    lines = changed_lines_by_file(diff)
    assert lines == {"app/a.py": {9}}
    assert [n for n, _, _ in changed_functions(SRC, lines["app/a.py"])] == ["Box.changed"]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_build_review_context_includes_function_and_callers(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/a.py").write_text(SRC.replace("y = x + 1", "y = x"))
    (tmp_path / "app/b.py").write_text("from app.a import Box\n\nv = Box().changed(5)\n")
    (tmp_path / "app/c.py").write_text("def helper():\n    return 0\n\nhelper()\n")  # ambiguous name
    (tmp_path / ".env").write_text("SECRET=1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    (tmp_path / "app/a.py").write_text(SRC.replace("Box().changed(2)", "Box().changed(3)"))
    _git(tmp_path, "commit", "-qam", "change")

    ctx = build_review_context(tmp_path, base, 10_000)
    assert "app/a.py :: Box.changed" in ctx and "y = x + 1" in ctx and "app/a.py :: helper" in ctx
    assert "app/b.py:3" in ctx            # call site in another file
    assert "def keep" not in ctx          # untouched method is not sent
    assert "app/c.py" not in ctx          # 'helper' is defined twice: no misleading call sites
    tiny = build_review_context(tmp_path, base, 10)
    assert "context truncated" in tiny


# ------------------------------------------------------------- second opinion
def test_second_opinion_triggers(policy, backlog, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    import dataclasses

    # The triggers are tested independently of the project config (foreman.yaml may switch the second reviewer off).
    reviewer = dataclasses.replace(
        policy.reviewer, model="first-model", second_model="second-model",
        second_when=("sensitive", "static_red", "truncated", "disagreement"))
    policy = dataclasses.replace(policy, reviewer=reviewer)
    pipe = Pipeline(policy, backlog, State(tmp_path / "s.json"))
    ok = ReviewVerdict(True)
    green = RiskResult(1, "green", [])
    plain = analyze([FileChange("app/routers/health.py", 5, 0)], policy)
    sens = analyze([FileChange("app/services/scraper.py", 5, 0)], policy)
    assert pipe.second_opinion_reasons(plain, green, ok) == []
    assert "sensitive paths" in pipe.second_opinion_reasons(sens, green, ok)
    assert "static risk is red" in pipe.second_opinion_reasons(plain, RiskResult(5, RED, []), ok)
    assert pipe.second_opinion_reasons(plain, green, ReviewVerdict(True, complete=False))
    assert pipe.second_opinion_reasons(plain, green, ReviewVerdict(False, available=False))
    assert pipe.second_opinion_reasons(plain, green, ReviewVerdict(True, inconsistent=True))


def test_no_second_opinion_without_second_model(policy, backlog, tmp_path):
    import dataclasses

    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    policy = dataclasses.replace(policy, reviewer=dataclasses.replace(policy.reviewer, second_model=None))
    pipe = Pipeline(policy, backlog, State(tmp_path / "s.json"))
    sens = analyze([FileChange("app/services/scraper.py", 5, 0)], policy)
    assert pipe.second_opinion_reasons(sens, RiskResult(5, RED, []), ReviewVerdict(False, available=False)) == []


def test_run_reviewer_uses_model_override_and_flags_truncation(policy, backlog, tmp_path, monkeypatch):
    from tools.foreman import proc

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return proc.ProcResult(0, env({"approve": True, "checklist": checklist(), "concerns": [], "summary": "s"}))

    monkeypatch.setattr(agents, "agy_bin", lambda: "agy")
    monkeypatch.setattr(agents.proc, "run", fake_run)
    pr = backlog.get("PR-00")
    big = "+" * (policy.reviewer.max_diff_chars + 1)
    v, _ = agents.run_reviewer(pr, "spec", big, policy, tmp_path, tmp_path / "r.log", model="neon-x")
    assert seen["cmd"][seen["cmd"].index("--model") + 1] == "neon-x"
    assert v.approve and not v.complete and v.reviewers == ["neon-x"]


def test_check_reviewer_command(policy, backlog, tmp_path, monkeypatch, capsys):
    from dataclasses import replace as dc_replace

    from tools.foreman import cli, proc
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    good = env({"approve": False, "checklist": checklist(), "summary": "s",
                "concerns": [{"severity": "blocker", "file": "app/services/canary.py",
                              "problem": "s is unbound", "evidence": "line 3"}]})
    rubber_stamp = env({"approve": True, "concerns": [], "summary": "lgtm"})
    outputs = {"good-model": good, "lazy-model": rubber_stamp}

    def fake_run(cmd, **kw):
        return proc.ProcResult(0, outputs[cmd[cmd.index("--model") + 1]])

    monkeypatch.setattr(agents, "agy_bin", lambda: "agy")
    monkeypatch.setattr(agents.proc, "run", fake_run)
    pol = dc_replace(policy, work_dir=tmp_path)
    pipe = Pipeline(pol, backlog, State(tmp_path / "s.json"))

    class A:  # argparse stand-in
        model = "good-model"
    assert cli.cmd_check_reviewer(pipe, A) == 0
    A.model = "lazy-model"
    assert cli.cmd_check_reviewer(pipe, A) == 1
    assert "FAIL" in capsys.readouterr().out
