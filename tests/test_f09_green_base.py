"""F-09: a red base stops the run, unless the failure is on the allow list or the owner forces it."""

from __future__ import annotations

from dataclasses import replace

from tools.foreman import gates
from tools.foreman.config import Gate, load_policy
from tools.foreman.gates import GateResult
from tools.foreman.risk import ReviewVerdict
from tools.foreman.tests.test_f09_converging_revise import _agents, _first, _pipe, _repo


def _res(name, failures=(), ok=None, type="pytest", timed_out=False):
    return GateResult(name, ok=not failures if ok is None else ok, failures=list(failures), type=type,
                      timed_out=timed_out)


def test_green_base_is_fine():
    assert gates.red_base({"unit": _res("unit"), "compile": _res("compile", type="command")}) == []


def test_failing_tests_crashes_and_timeouts_are_reported():
    red = gates.red_base({
        "unit": _res("unit", ["tests/test_x.py::test_a"]),
        "compile": _res("compile", ok=False, type="command"),
        "slow": _res("slow", ok=False, timed_out=True),
    })
    assert any("unit: 1 failing" in r and "test_a" in r for r in red)
    assert any("compile: command failed" in r for r in red)
    assert any("slow: timed out" in r for r in red)


def test_allow_list_by_gate_and_by_test_pattern():
    base = {"unit": _res("unit", ["test_x.py::test_flaky", "test_y.py::test_real"]),
            "lint": _res("lint", ["E501 a.py"], type="lint")}
    red = gates.red_base(base, ("lint", "unit::*test_flaky"))
    assert len(red) == 1 and "test_real" in red[0] and "test_flaky" not in red[0]
    assert gates.red_base(base, ("lint", "unit::test_*")) == []


def test_allow_list_is_read_from_foreman_yaml(tmp_path):
    (tmp_path / "foreman.yaml").write_text("baseline:\n  allowed_failures: ['unit::*flaky*']\n")
    assert load_policy(tmp_path).base_allowed_failures == ("unit::*flaky*",)


def test_red_base_blocks_the_run_with_an_explanation(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    pipe.policy = replace(pipe.policy, gates=(Gate("broken", "false"),))
    seen = _agents(monkeypatch, [_first], [ReviewVerdict(True, reviewers=["r"])])
    pr = pipe.backlog.get("PR-20")
    out = pipe.run(pr, no_refresh=True)
    assert out.status == "blocked" and "is red" in out.message and "broken" in out.message
    assert "allowed_failures" in out.message and "--force" in out.message
    assert seen["previous"] == []  # nothing was implemented or reviewed

    pipe.policy = replace(pipe.policy, base_allowed_failures=("broken",))
    out = pipe.run(pr, no_refresh=True)
    assert out.status == "awaiting_approval", out.message


def test_a_flaky_base_failure_is_run_again_before_blocking(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    flag = tmp_path / "failed-once"
    # fails the first time it runs, passes afterwards
    pipe.policy = replace(pipe.policy, gates=(Gate("flaky", f"test -e {flag} || {{ touch {flag}; false; }}"),))
    _agents(monkeypatch, [_first], [ReviewVerdict(True, reviewers=["r"])])
    out = pipe.run(pipe.backlog.get("PR-20"), no_refresh=True)
    assert out.status == "awaiting_approval", out.message
    # the fresh, green result replaced the cached red one
    assert gates.red_base(gates.load_baseline(pipe.policy, _head(repo))) == []


def _head(repo):
    import subprocess
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
