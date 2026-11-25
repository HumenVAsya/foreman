"""Guard rails: forbidden/human paths, test integrity, lint gate, golden outputs, stale approve, stats."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path

from tools.foreman import gates, integrity
from tools.foreman.backlog import RoadmapPR
from tools.foreman.config import Gate
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.gates import GateResult, count_findings, regressions
from tools.foreman.risk import BLOCKED, RED, ReviewVerdict, RiskResult, score

OK = ReviewVerdict(approve=True)


def mk(ct="safe"):
    return RoadmapPR(id="PR-05", title="x", impact=3, effort=1, change_type=ct)


# ------------------------------------------------------------------ paths
def test_bot_code_is_forbidden(policy):
    for path in ("tools/foreman/risk.py", "tools/foreman/prompts/reviewer.md", "tools/foreman/tests/test_x.py",
                 ".pre-commit-config.yaml", "docs/TECH_DEBT_ROADMAP.md", "docs/TECH_DEBT.md"):
        r = score(mk(), policy, analyze([FileChange(path, 1, 0), FileChange("tests/t.py", 1, 0)], policy), OK)
        assert r.tier == BLOCKED, path


def test_architecture_doc_stays_editable(policy):
    d = analyze([FileChange("docs/ARCHITECTURE.md", 5, 1), FileChange("tests/t.py", 1, 0)], policy)
    assert not d.forbidden and not d.human


def test_human_paths_force_red(policy):
    for path in ("tests/conftest.py", "tests/users/conftest.py", "pyproject.toml", "uv.lock"):
        d = analyze([FileChange(path, 1, 0), FileChange("tests/test_a.py", 5, 0)], policy)
        r = score(mk(ct="tests_only"), policy, d, OK)
        assert r.tier == RED and any("human-only" in x for x in r.reasons), path


def test_golden_rewrite_adds_points_but_new_goldens_do_not(policy):
    new = analyze([FileChange("tests/fixtures/landings/vsl/expected/index.html", 50, 0),
                   FileChange("tests/golden/test_stages.py", 40, 0)], policy)
    rewritten = analyze([FileChange("tests/fixtures/landings/vsl/expected/index.html", 3, 2),
                         FileChange("tests/golden/test_stages.py", 1, 0)], policy)
    assert not new.golden and rewritten.golden
    a, b = score(mk(), policy, new, OK), score(mk(), policy, rewritten, OK)
    assert b.score == a.score + 3 and any("golden" in x for x in b.reasons)


# ------------------------------------------------------------------ test integrity
DIFF_WEAKEN = """diff --git a/tests/test_a.py b/tests/test_a.py
--- a/tests/test_a.py
+++ b/tests/test_a.py
@@ -1,9 +1,6 @@
-def test_old():
-    assert f() == 1
-    assert g() == 2
+@pytest.mark.skip(reason="flaky")
 def test_kept():
-    assert h() == 3
+    pass
diff --git a/app/x.py b/app/x.py
--- a/app/x.py
+++ b/app/x.py
@@ -1 +1 @@
-def test_helper(): pass
+def test_helper(): return 1
"""

DIFF_RENAME_OK = """diff --git a/tests/test_a.py b/tests/test_a.py
--- a/tests/test_a.py
+++ b/tests/test_a.py
@@ -1,2 +1,3 @@
-def test_old_name():
-    assert f() == 1
+def test_new_name():
+    assert f() == 1
+    assert f() != 2
"""


def test_scan_finds_removed_tests_asserts_and_skips(policy):
    found = integrity.scan_test_diff(DIFF_WEAKEN, policy.test_paths)
    text = "\n".join(found)
    assert "test_old" in text and "skip/xfail" in text and "3 more assertion(s) removed" in text
    assert "app/x.py" not in text  # not a test path


def test_scan_ignores_rename_and_new_tests(policy):
    assert integrity.scan_test_diff(DIFF_RENAME_OK, policy.test_paths) == [
        "tests/test_a.py: test function(s) removed: test_old_name"]
    # a pure rename still shows up: it is cheap for a human to confirm, and the count check would not catch it


def test_collection_disabled_is_flagged(policy):
    d = "diff --git a/tests/conftest.py b/tests/conftest.py\n+++ b/tests/conftest.py\n+collect_ignore = ['test_a.py']\n"
    assert any("collection disabled" in f for f in integrity.scan_test_diff(d, policy.test_paths))


def test_findings_force_red(policy):
    d = analyze([FileChange("app/x.py", 5, 0), FileChange("tests/t.py", 5, 0)], policy)
    r = score(mk(ct="tests_only"), policy, d, OK, test_findings=["tests/t.py: test function(s) removed: test_a"])
    assert r.tier == RED and any("weakened" in x for x in r.reasons) and any("test_a" in x for x in r.reasons)


def test_count_findings():
    base = {"unit-tests": GateResult("unit-tests", True, type="pytest", total=100, skipped=2)}
    cur = {"unit-tests": GateResult("unit-tests", True, type="pytest", total=97, skipped=4)}
    found = count_findings(cur, base)
    assert "3 fewer test(s)" in found[0] and "2 more skipped" in found[1]
    old_cache = {"unit-tests": GateResult("unit-tests", True)}  # cached before counts existed
    assert count_findings(cur, old_cache) == []


def test_junit_stats(tmp_path):
    x = tmp_path / "j.xml"
    x.write_text('<testsuites><testsuite>'
                 '<testcase classname="tests.test_a" name="ok"/>'
                 '<testcase classname="tests.test_a" name="bad"><failure/></testcase>'
                 '<testcase classname="tests.test_a" name="sk"><skipped/></testcase>'
                 '</testsuite></testsuites>')
    assert gates.junit_stats(x) == (["test_a::bad"], 3, 1)


# ------------------------------------------------------------------ gates
def test_pytest_crash_is_not_hidden_by_failing_baseline():
    base = {"unit-tests": GateResult("unit-tests", False, failures=["test_a::x"], type="pytest")}
    crashed = {"unit-tests": GateResult("unit-tests", False, failures=[], tail="ImportError", type="pytest")}
    assert [r.reason for r in regressions(crashed, base)] == ["command failed (no test results)"]
    fixed = {"unit-tests": GateResult("unit-tests", True, failures=[], type="pytest")}
    assert regressions(fixed, base) == []


RUFF = json.dumps([
    {"filename": "/wt/app/a.py", "code": "F821", "message": "Undefined name `s`", "location": {"row": 3}},
    {"filename": "/wt/app/a.py", "code": "F821", "message": "Undefined name `s`", "location": {"row": 9}},
    {"filename": "/wt/app/b.py", "code": "F401", "message": "`os` imported but unused", "location": {"row": 1}},
])


def test_lint_keys_are_relative_and_line_independent(tmp_path):
    keys = gates.lint_violations(RUFF.replace("/wt", str(tmp_path)), tmp_path)
    assert keys == ["app/a.py::F821::Undefined name `s`", "app/a.py::F821::Undefined name `s`#2",
                    "app/b.py::F401::`os` imported but unused"]
    assert gates.lint_violations("error: ruff not found", tmp_path) is None
    noisy = "Downloading ruff [10MiB]\nInstalled 1 package\n" + RUFF.replace("/wt", str(tmp_path))
    assert len(gates.lint_violations(noisy, tmp_path)) == 3


def test_lint_only_new_violations_count():
    base = {"lint": GateResult("lint", False, failures=["app/b.py::F401::x"], type="lint")}
    same = {"lint": GateResult("lint", False, failures=["app/b.py::F401::x"], type="lint")}
    new = {"lint": GateResult("lint", False, failures=["app/b.py::F401::x", "app/a.py::F821::Undefined name `s`"],
                              type="lint")}
    assert regressions(same, base) == []
    regs = regressions(new, base)
    assert regs[0].reason == "1 new lint violation(s)" and "F821" in regs[0].details
    broken = {"lint": GateResult("lint", False, failures=[], type="lint")}  # ruff unavailable everywhere
    assert regressions(broken, {"lint": GateResult("lint", False, type="lint")}) == []


def test_lint_gate_runs_command(tmp_path):
    out = RUFF.replace("/wt", str(tmp_path)).replace("'", "")
    (tmp_path / "out.json").write_text(out)
    res = gates.run_gate(Gate("lint", "cat out.json", type="lint"), tmp_path)
    assert not res.ok and len(res.failures) == 3 and res.type == "lint"
    (tmp_path / "out.json").write_text("[]")
    assert gates.run_gate(Gate("lint", "cat out.json", type="lint"), tmp_path).ok


def test_lint_gate_in_policy(policy):
    lint = [g for g in policy.gates if g.type == "lint"]
    assert lint and "--output-format json" in lint[0].cmd and "--exit-zero" in lint[0].cmd


def test_baseline_key_depends_on_gate_commands(policy, tmp_path):
    p1 = replace(policy, work_dir=tmp_path)
    p2 = replace(p1, gates=p1.gates + (Gate("extra", "true"),))
    assert gates.baseline_key(p1, "abc") != gates.baseline_key(p2, "abc")
    gates.save_baseline(p1, "abc", {"g": GateResult("g", True)})
    assert gates.load_baseline(p1, "abc") is not None and gates.load_baseline(p2, "abc") is None


# ------------------------------------------------------------------ auto-merge
def test_sensitive_auto_merge_follows_the_policy_switch(policy, backlog, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    strict = replace(policy, merge={**policy.merge, "auto_merge_sensitive": False})
    pipe = Pipeline(strict, backlog, State(tmp_path / "s.json"))
    assert pipe._can_local_auto_merge(RiskResult(3, "yellow", []), OK, "yellow", sensitive=False)
    assert not pipe._can_local_auto_merge(RiskResult(3, "yellow", []), OK, "yellow", sensitive=True)
    assert not pipe._can_local_auto_merge(RiskResult(1, "green", []), OK, "green", sensitive=True)

    # this repository (decision 0010): sensitive yellow merges when the review approves; red never does
    assert policy.merge.get("auto_merge_sensitive") is True
    pipe = Pipeline(policy, backlog, State(tmp_path / "s2.json"))
    assert pipe._can_local_auto_merge(RiskResult(3, "yellow", []), OK, "yellow", sensitive=True)
    assert not pipe._can_local_auto_merge(RiskResult(5, "red", []), OK, "yellow", sensitive=True)
    assert not pipe._can_local_auto_merge(RiskResult(3, "yellow", []), None, "yellow", sensitive=True)


# ------------------------------------------------------------------ git integration
def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def _pipe(policy, backlog, repo, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    pol = replace(policy, repo_root=repo, work_dir=tmp_path / "wd", spec_refresh=None)  # never call a real agent
    return Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))


def test_approve_refuses_when_main_moved(policy, backlog, tmp_path):
    repo = _repo(tmp_path)
    pr = backlog.get("PR-05")
    _git(repo, "checkout", "-qb", pr.branch)
    (repo / "b.txt").write_text("pr\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "pr work\n\nDebt-PR: PR-05")
    _git(repo, "checkout", "-q", "main")
    pipe = _pipe(policy, backlog, repo, tmp_path)

    (repo / "c.txt").write_text("someone else\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "main moved")
    out = pipe.approve(pr)
    assert out.status == "failed" and "--revise" in out.message
    assert "Debt-PR: PR-05" not in _git(repo, "log", "-1", "--format=%B")

    _git(repo, "checkout", "-q", pr.branch)
    _git(repo, "rebase", "-q", "main")
    _git(repo, "checkout", "-q", "main")
    out = pipe.approve(pr)
    assert out.status == "merged", out.message


def test_approve_dirty_main_does_not_raise(policy, backlog, tmp_path):
    repo = _repo(tmp_path)
    pr = backlog.get("PR-05")
    _git(repo, "branch", pr.branch)
    (repo / "a.txt").write_text("dirty\n")
    out = _pipe(policy, backlog, repo, tmp_path).approve(pr)
    assert out.status == "failed" and "uncommitted" in out.message


def test_reject_is_remembered_for_stats(policy, backlog, tmp_path):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.state.update("PR-05", status="awaiting_approval", risk="green", score=1, attempts=1)
    pipe.reject(backlog.get("PR-05"))
    assert pipe.state.get("PR-05") == {}
    assert pipe.state.data["rejected"][0]["risk"] == "green"


def test_stats(policy, backlog, tmp_path, capsys):
    from tools.foreman import cli

    repo = _repo(tmp_path)
    for i, (pr, risk, who) in enumerate([("PR-05", "green (1)", "auto (green)"), ("PR-02", "red (5)", "human")]):
        (repo / f"f{i}").write_text("x")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", f"{pr}: t\n\nDebt-PR: {pr}\nDebt-Risk: {risk}\nDebt-Approved: {who}\n")
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.state.update("PR-05", attempts=1, reviewer_approved=True, tokens={"implementer": {"total_tokens": 1000}})
    pipe.state.update("PR-02", attempts=2, review_concerns=["x"])
    assert cli.cmd_stats(pipe, None) == 0
    out = capsys.readouterr().out
    assert "PR-05" in out and "auto (green)" in out and "1,000" in out
    assert "merged 2/" in out and "auto-merged 1" in out and "first-attempt pass rate 1/2" in out


# ------------------------------------------------------------------ end to end
def test_pipeline_run_end_to_end(policy, backlog, tmp_path, monkeypatch):
    """Fake agents, real git: implement -> gates -> findings -> review -> score -> local auto-merge."""
    from tools.foreman import agents, proc
    from tools.foreman.progress import AgentStream

    repo = _repo(tmp_path)
    (repo / "tests").mkdir()
    (repo / "tests/test_a.py").write_text("def test_one():\n    assert 1\n\ndef test_two():\n    assert 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "tests")
    pipe = _pipe(policy, backlog, repo, tmp_path)
    pipe.policy = replace(pipe.policy, gates=(Gate("ok", "true"),), reviewer=replace(pipe.policy.reviewer,
                                                                                       second_model=None))
    pr = replace(backlog.get("PR-05"), verify=())

    def implementer(weaken):
        def run(pr_, spec, policy, wt, log_path, feedback=None, revision=False):
            (wt / "app.py").write_text("x = 1\n")
            if weaken:  # drop a test, as a lazy agent would
                (wt / "tests/test_a.py").write_text("def test_one():\n    assert 1\n")
            else:
                (wt / "tests/test_b.py").write_text("def test_b():\n    assert 3\n")
            return proc.ProcResult(0, ""), {"total_tokens": 5}, AgentStream("implementer", pr_.id, wt)
        return run

    seen = {}

    def reviewer(pr_, spec, diff, policy, wt, log_path, context="", checks="", model=None):
        seen["checks"] = checks
        return ReviewVerdict(True, reviewers=["fake"]), {"total_tokens": 3}

    monkeypatch.setattr(agents, "run_reviewer", reviewer)

    # 1) honest change: green, auto-merged
    monkeypatch.setattr(agents, "run_implementer", implementer(weaken=False))
    out = pipe.run(pr, force=True, auto_approve="green")
    assert out.status == "merged", (out.status, out.message, out.risk and out.risk.reasons)
    assert "Foreman-Approved: auto (green)" in _git(repo, "log", "-1", "--format=%B")

    # 2) weakening change: red, reviewer told about it, not merged
    pr2 = replace(backlog.get("PR-02"), verify=())
    monkeypatch.setattr(agents, "run_implementer", implementer(weaken=True))
    out = pipe.run(pr2, force=True, auto_approve="yellow")
    assert out.status == "awaiting_approval" and out.risk.tier == RED
    assert any("test_two" in r for r in out.risk.reasons)
    assert "INTEGRITY WARNINGS" in seen["checks"] and "test_two" in seen["checks"]
    assert pipe.state.get("PR-02")["test_findings"]
