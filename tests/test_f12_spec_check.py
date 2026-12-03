"""F-12: acceptance criteria name tests, the spec is checked before any work, and each criterion is proven by a named
test that fails on the base commit."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from foreman import acceptance, agents, cli, proof, spec_refresh, speccheck
from foreman.backlog import Backlog, RoadmapPR
from foreman.config import load_policy
from foreman.risk import score

PY = sys.executable

GOOD = """## PR-07: Fix add

**Why.** `add` subtracts.

**Changes**
- `calc.py` `add`: return the sum.

**Acceptance**
- Given 2 and 3, when added, then the result is 5
  → `tests/test_add.py::test_add_sums`
- Given the old zero test, then it still passes → `tests/test_old.py::test_zero`
- The result is fast

**Not in this PR:** subtraction.

**Verification**
- unit tests.
"""


# --------------------------------------------------------------------------------------------- acceptance
def test_parse_criteria_with_continuation_lines_and_refs():
    cs = acceptance.parse(GOOD)
    assert [c.index for c in cs] == [1, 2, 3]
    assert "the result is 5" in cs[0].text and cs[0].tests == [("tests/test_add.py", "test_add_sums")]
    assert cs[1].tests == [("tests/test_old.py", "test_zero")]
    assert cs[2].tests == []
    # the block ends at the next bold label: nothing from "Not in this PR" or "Verification" leaks in
    assert all("subtraction" not in c.text and "unit tests" not in c.text for c in cs)


def test_class_tests_and_parametrized_ids():
    spec = "**Acceptance**\n- x → `tests/test_a.py::TestA::test_b[1-2]`\n"
    (c,) = acceptance.parse(spec)
    assert c.tests == [("tests/test_a.py", "TestA::test_b[1-2]")]
    assert acceptance._last("TestA::test_b[1-2]") == "test_b"


def test_no_acceptance_block_means_no_criteria():
    assert acceptance.parse("## PR-1: x\n\n**Why.** y\n") == []


def test_spec_refresh_may_not_touch_acceptance():
    changed = GOOD.replace("the result is 5", "the result is positive")
    assert any("Acceptance" in p for p in spec_refresh.validate(GOOD, changed))
    assert not any("Acceptance" in p for p in spec_refresh.validate(GOOD, GOOD.replace("subtracts", "is wrong")))


# ------------------------------------------------------------------------------------------- static check
def _project(tmp_path: Path, spec_check: dict | None = None, prove: bool = True, spec: str = GOOD) -> Path:
    repo = tmp_path / "proj"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "config", k, v], cwd=repo, check=True)
    cfg = {"base_branch": "main", "test_paths": ["tests/*"], "roadmap_md": "docs/R.md",
           "context_file": "docs/ctx.md"}
    if spec_check is not None:
        cfg["spec_check"] = spec_check
    if prove:
        cfg["prove"] = {"cmd": f"{PY} -m pytest -q -p no:cacheprovider {{files}}", "timeout": 120}
    files = {
        "foreman.yaml": yaml.safe_dump(cfg),
        ".gitignore": ".foreman/\n__pycache__/\n",
        "docs/roadmap.yaml": yaml.safe_dump({"prs": [{"id": "PR-07", "title": "Fix add", "impact": 3,
                                                       "effort": 1, "change_type": "safe"}]}),
        "docs/R.md": "# Roadmap\n\n" + spec,
        "docs/ctx.md": "Output: sums.\n",
        "docs/decisions/0001-sums.md": "# Sums are exact integers\n",
        "calc.py": "def add(a, b):\n    return a - b\n",
        "tests/__init__.py": "",
        "tests/test_old.py": "from calc import add\n\ndef test_zero():\n    assert add(0, 0) == 0\n",
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
    return repo


def _pr() -> RoadmapPR:
    return RoadmapPR(id="PR-07", title="Fix add", impact=3, effort=1, change_type="safe")


def test_a_good_spec_has_only_the_untested_criterion_warning(tmp_path):
    policy = load_policy(_project(tmp_path))
    issues, n = speccheck.static_check(policy, _pr(), GOOD)
    assert n == 3
    assert [i.severity for i in issues] == ["warn", "info"]
    assert "criterion 3 names no test" in issues[0].problem
    assert "tests/test_add.py" in issues[1].problem  # a new file: info only


def test_missing_sections_and_tests_outside_test_paths(tmp_path):
    policy = load_policy(_project(tmp_path))
    spec = "## PR-07: x\n\n**Changes**\n- y\n\n**Acceptance**\n- z → `app/check.py::test_z`\n"
    issues, _ = speccheck.static_check(policy, _pr(), spec)
    texts = [i.text() for i in issues]
    assert "[error] required section 'Why' is missing" in texts
    assert "[error] required section 'Verification' is missing" in texts
    assert any("'Not in this PR' is missing" in t and t.startswith("[warn]") for t in texts)
    assert any("`app/check.py` is not under the test paths" in t for t in texts)


def test_sections_come_from_the_config(tmp_path):
    policy = load_policy(_project(tmp_path, {"required_sections": ["Why"], "recommended_sections": []}))
    issues, _ = speccheck.static_check(policy, _pr(), "## PR-07: x\n\n**Why.** y\n")
    assert issues == []


def test_without_acceptance_the_warning_says_why_it_matters(tmp_path):
    policy = load_policy(_project(tmp_path))
    issues, _ = speccheck.static_check(policy, _pr(), GOOD.split("**Acceptance**")[0] + "**Verification**\n- x\n")
    assert any("nothing proves the PR does what it promises" in i.problem for i in issues)


# ------------------------------------------------------------------------------------------------ critic
def test_parse_critic_variants():
    ok = {"structured_output": {"verdict": "gaps", "summary": "s", "issues": [
        {"severity": "blocker", "problem": "contradicts decision 0001", "quote": "q", "question": "which?"},
        {"severity": "minor", "problem": "nit"}, {"severity": "major", "problem": " "}]}}
    verdict, summary, issues = speccheck.parse_critic(ok)
    assert verdict == "gaps" and summary == "s"
    assert [(i.severity, i.source) for i in issues] == [("error", "critic"), ("info", "critic")]
    assert issues[0].question == "which?"
    embedded = {"response": 'sure: {"verdict": "ok", "issues": [], "summary": "fine"}'}
    assert speccheck.parse_critic(embedded)[0] == "ok"
    assert speccheck.parse_critic(None)[0] == "unavailable"
    assert speccheck.parse_critic({"structured_output": {"verdict": "maybe"}})[0] == "unavailable"
    # "ok" with a real problem is not ok
    assert speccheck.parse_critic({"structured_output": {"verdict": "ok", "summary": "",
                                   "issues": [{"severity": "major", "problem": "gap"}]}})[0] == "gaps"


def _fake_agy(tmp_path: Path, out: dict, monkeypatch) -> Path:
    seen = tmp_path / "prompt.txt"
    script = tmp_path / "agy"
    payload = tmp_path / "out.json"
    payload.write_text(json.dumps(out))
    script.write_text(f"#!{PY}\nimport sys\n"
                      f"open({str(seen)!r}, 'w').write(sys.argv[sys.argv.index('-p') + 1])\n"
                      f"print(open({str(payload)!r}).read())\n")
    script.chmod(0o755)
    monkeypatch.setattr(agents, "agy_bin", lambda: str(script))
    return seen


def test_critic_gets_spec_context_decisions_and_static_findings(tmp_path, monkeypatch):
    repo = _project(tmp_path, {"enabled": True, "critic": {"model": "m", "timeout": 60}})
    seen = _fake_agy(tmp_path, {"structured_output": {"verdict": "gaps", "summary": "one gap", "issues": [
        {"severity": "major", "problem": "what about negative numbers?", "question": "allow negatives?"}]},
        "usage": {"total_tokens": 7}}, monkeypatch)
    policy = load_policy(repo)
    sc, usage = speccheck.run(policy, _pr(), GOOD)
    prompt = seen.read_text()
    assert "## PR-07: Fix add" in prompt and "Output: sums." in prompt
    assert "0001-sums.md: Sums are exact integers" in prompt and "criterion 3 names no test" in prompt
    assert sc.critic == "gaps" and usage == {"total_tokens": 7}
    assert any(i.source == "critic" and i.question == "allow negatives?" for i in sc.issues)
    assert not speccheck.blocking(policy, sc)  # warn mode by default, and no error anyway


def test_block_mode_blocks_on_errors_only(tmp_path):
    policy = load_policy(_project(tmp_path, {"enabled": True, "mode": "block"}))
    bad, _ = speccheck.run(policy, _pr(), "## PR-07: x\n\n**Changes**\n- y\n", critic=False)
    assert speccheck.blocking(policy, bad)
    good, _ = speccheck.run(policy, _pr(), GOOD, critic=False)
    assert not speccheck.blocking(policy, good)


def test_run_stops_before_any_work_when_the_spec_is_not_ready(tmp_path):
    from foreman.pipeline import Pipeline
    from foreman.state import State

    bad = "## PR-07: Fix add\n\n**Changes**\n- y\n"
    repo = _project(tmp_path, {"enabled": True, "mode": "block"}, spec=bad)
    policy = load_policy(repo)
    p = Pipeline(policy, Backlog.load(policy.roadmap_yaml), State(tmp_path / "state.json"))
    out = p.run(p.backlog.get("PR-07"))
    assert out.status == "blocked" and "spec is not ready" in out.message and "'Why' is missing" in out.message
    assert not (policy.worktrees_dir / "PR-07").exists()  # no worktree, no baseline: nothing was started
    report = (policy.reports_dir / "PR-07.md").read_text()
    assert "## Spec check: 2 error(s)" in report


def test_cli_spec_check_exit_codes(tmp_path, capsys):
    repo = _project(tmp_path, {"enabled": True})
    assert cli.main(["--repo", str(repo), "spec", "check", "PR-07"]) == 0
    out = capsys.readouterr().out
    assert "3 acceptance criteria" in out and "AC1:" in out and "tests/test_add.py::test_add_sums" in out
    bad = _project(tmp_path / "b", {"enabled": True}, spec="## PR-07: Fix add\n\n**Changes**\n- y\n")
    assert cli.main(["--repo", str(bad), "spec", "check", "PR-07", "--no-critic"]) == 1


# ------------------------------------------------------------------------------------------------ coverage
def _branch(repo: Path, files: dict[str, str]) -> str:
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-q", "-b", "pr"], cwd=repo, check=True)
    for rel, text in files.items():
        (repo / rel).write_text(text)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "pr"], cwd=repo, check=True)
    return base


def test_coverage_proven_not_proven_missing_untested(tmp_path):
    repo = _project(tmp_path)
    base = _branch(repo, {
        "calc.py": "def add(a, b):\n    return a + b\n",
        "tests/test_add.py": ("from calc import add\n\n"
                              "def test_add_sums():\n    assert add(2, 3) == 5\n\n"
                              "def test_add_zero():\n    assert add(0, 0) == 0\n"),
    })
    policy = load_policy(repo)
    policy.worktrees_dir.mkdir(parents=True, exist_ok=True)
    pf = proof.run(policy, repo, repo, base, _pr())
    spec = ("**Acceptance**\n"
            "- sums → `tests/test_add.py::test_add_sums`\n"
            "- zero still works → `tests/test_add.py::test_add_zero`\n"
            "- old zero → `tests/test_old.py::test_zero`\n"
            "- negative → `tests/test_add.py::test_add_negative`\n"
            "- fast\n")
    cov = acceptance.coverage(acceptance.parse(spec), repo, pf)
    assert [c.status for c in cov] == ["proven", "not_proven", "not_proven", "missing", "untested"]
    assert "passes on base" in cov[1].detail and "was not changed by the PR" in cov[2].detail
    assert "does not exist" in cov[3].detail
    assert acceptance.summary(cov) == "acceptance: 1 of 5 criteria proven by a test that fails on base"


def test_an_import_error_on_base_proves_every_named_test_of_the_module(tmp_path):
    repo = _project(tmp_path)
    base = _branch(repo, {
        "calc.py": "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n",
        "tests/test_mul.py": "from calc import mul\n\ndef test_mul():\n    assert mul(2, 3) == 6\n",
    })
    policy = load_policy(repo)
    policy.worktrees_dir.mkdir(parents=True, exist_ok=True)
    pf = proof.run(policy, repo, repo, base, _pr())
    cov = acceptance.coverage(acceptance.parse("**Acceptance**\n- mul → `tests/test_mul.py::test_mul`\n"), repo, pf)
    assert cov[0].status == "proven"


def test_unproven_criteria_cost_points_once(tmp_path):
    policy = load_policy(_project(tmp_path))
    plain = score(_pr(), policy)
    two = score(_pr(), policy, acceptance_unproven=2, acceptance_total=5)
    assert two.score == plain.score + 2
    assert any("2 of 5 criteria not proven" in r for r in two.reasons)


def test_review_checks_and_report_list_the_criteria(tmp_path):
    from foreman.pipeline import Pipeline, Tokens
    from foreman.risk import RiskResult
    from foreman.state import State

    policy = load_policy(_project(tmp_path))
    p = Pipeline(policy, Backlog.load(policy.roadmap_yaml), State(tmp_path / "state.json"))
    p.last_acceptance = [acceptance.Coverage(1, "sums", "proven", "every named test fails on base"),
                         acceptance.Coverage(2, "fast", "untested", "names no test")]
    p.last_spec_check = speccheck.SpecCheck([speccheck.SpecIssue("warn", "criterion 2 names no test")],
                                            critic="ok", summary="fine", criteria=2)
    checks = p.review_checks(_pr())
    assert "acceptance: 1 of 2 criteria proven" in checks and "criterion 2: untested" in checks
    report = p.write_report(_pr(), RiskResult(3, "yellow", []), None, None, 1, [], Tokens()).read_text()
    assert "## Spec check: 0 error(s), 1 warning(s) · critic: ok" in report
    assert "## Acceptance: acceptance: 1 of 2" in report and "✔ 1. sums" in report and "? 2. fast" in report


def test_the_implementer_is_told_to_write_the_named_tests():
    prompt = agents.build_implementer_prompt(_pr(), GOOD, load_policy(
        Path(__file__).parent / "fixtures" / "automation"))
    assert "write exactly those tests" in prompt and "must FAIL there" in prompt


def test_a_module_that_cannot_be_imported_on_base_proves_all_its_named_tests(tmp_path):
    """pytest reports an import error as one case named after the module, not per test (PR-44, 2026-12-03)."""
    repo = _project(tmp_path)
    base = _branch(repo, {
        "calc.py": "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n",
        "tests/test_ops.py": ("from calc import mul\n\n"
                              "def test_mul_two():\n    assert mul(2, 3) == 6\n\n"
                              "def test_mul_zero():\n    assert mul(0, 3) == 0\n"),
    })
    policy = load_policy(repo)
    policy.worktrees_dir.mkdir(parents=True, exist_ok=True)
    pf = proof.run(policy, repo, repo, base, _pr())
    assert pf.status == "proves"
    spec = ("**Acceptance**\n- two → `tests/test_ops.py::test_mul_two`\n"
            "- zero → `tests/test_ops.py::test_mul_zero`\n- missing → `tests/test_ops.py::test_mul_neg`\n")
    cov = acceptance.coverage(acceptance.parse(spec), repo, pf)
    assert [c.status for c in cov] == ["proven", "proven", "missing"]


def test_module_level_failure_id_is_recognised():
    class P:
        status, failing, modules = "proves", ["test_ops"], ["tests/test_ops.py"]
    tmp = Path(__file__).parent
    cs = [acceptance.Criterion(1, "x", [("tests/test_f12_spec_check.py", "test_parse_criteria_with_continuation_lines_and_refs")])]
    P.modules = ["tests/test_f12_spec_check.py"]
    P.failing = ["test_f12_spec_check"]
    assert acceptance.coverage(cs, tmp.parent, P)[0].status == "proven"
