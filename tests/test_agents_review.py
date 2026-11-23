from tools.foreman.agents import build_implementer_prompt, parse_review, usage_of
from tools.foreman.backlog import RoadmapPR
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.gates import GateResult, must_pass
from tools.foreman.risk import ReviewVerdict, score

# Real envelope captured from the PR-00 pilot: reviewer tried Bash, got denied, returned nothing.
DENIED = (
    'warning: --mode plan has no effect while slash command expansion is disabled.\n'
    '{"conversation_id":"x","status":"SUCCESS","response":"","num_turns":1,'
    '"usage":{"input_tokens":29742,"output_tokens":742,"thinking_tokens":694,'
    '"cache_read_tokens":0,"total_tokens":30484},'
    '"denied_actions":[{"action":"command","display_name":"Bash"}]}\n'
)
OK = '{"conversation_id":"y","status":"SUCCESS","structured_output":{"approve":true,"concerns":[],"summary":"fine"},"usage":{"total_tokens":10}}'


def test_reviewer_denied_is_unavailable_not_rejected():
    v = parse_review(DENIED)
    assert not v.available and not v.approve
    assert "unavailable" in v.concerns[0]


def test_reviewer_structured_output():
    v = parse_review(OK)
    assert v.available and v.approve and v.summary == "fine"


def test_reviewer_response_string_fallback():
    out = '{"status":"SUCCESS","response":"```json\\n{\\"approve\\": false, \\"concerns\\": [\\"x\\"], \\"summary\\": \\"s\\"}\\n```"}'
    v = parse_review(out)
    assert v.available and not v.approve
    assert [(i.severity, i.problem) for i in v.issues] == [("major", "x")]  # legacy strings count as major


def test_usage_extracted():
    assert usage_of(DENIED)["total_tokens"] == 30484
    assert usage_of("plain text") is None


def test_unavailable_review_reason(policy):
    pr = RoadmapPR(id="PR-05", title="x", impact=3, effort=1, change_type="safe")
    diff = analyze([FileChange("app/x.py", 5, 0), FileChange("tests/t.py", 5, 0)], policy)
    r = score(pr, policy, diff, ReviewVerdict(False, ["reviewer unavailable"], available=False))
    assert any("unavailable" in x for x in r.reasons)


def test_tests_and_scripts_are_discounted(policy):
    pr = RoadmapPR(id="PR-00", title="x", impact=3, effort=1, change_type="tests_only")
    files = [FileChange("scripts/check_landing.py", 593, 0), FileChange("tests/test_x.py", 413, 0),
             FileChange("scripts/a.py", 500, 0), FileChange("run_ticket.py", 15, 7)]
    diff = analyze(files, policy)
    assert diff.changed_lines == 1528
    assert round(diff.weighted_lines) == round(1506 * 0.25 + 22)
    r = score(pr, policy, diff, ReviewVerdict(True))
    assert (r.tier, r.score) == ("green", 1), r.reasons  # +1 size only, no longer forced red


def test_must_pass():
    regs = must_pass({"verify-1": GateResult("verify-1", ok=False, tail="ImportError"),
                      "verify-2": GateResult("verify-2", ok=True)})
    assert [r.gate for r in regs] == ["verify-1"]


def test_backlog_verify_loaded(backlog):
    assert backlog.get("PR-00").verify
    assert "not db" in backlog.get("PR-00").verify[0]


def test_effort_not_duplicated_for_suffixed_models(monkeypatch):
    from tools.foreman import agents
    from tools.foreman.config import AgentSettings
    monkeypatch.setattr(agents, "agy_bin", lambda: "agy")
    with_suffix = agents._base_cmd(AgentSettings(model="gemini-4-neon-high", effort="high"), "p", "plan", False)
    plain = agents._base_cmd(AgentSettings(model="some-model", effort="high"), "p", "plan", False)
    assert "--effort" not in with_suffix and "gemini-4-neon-high" in with_suffix
    assert plain[plain.index("--effort") + 1] == "high"


def test_local_auto_merge_rules(policy, backlog, tmp_path):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.risk import RiskResult
    from tools.foreman.state import State

    pipe = Pipeline(policy, backlog, State(tmp_path / "state.json"))
    ok_rev = ReviewVerdict(approve=True)
    bad_rev = ReviewVerdict(approve=False, concerns=["bug"])
    unavail = ReviewVerdict(approve=False, available=False)

    assert pipe._can_local_auto_merge(RiskResult(1, "green", []), ok_rev, "green")
    assert not pipe._can_local_auto_merge(RiskResult(3, "yellow", []), ok_rev, "green")
    assert pipe._can_local_auto_merge(RiskResult(3, "yellow", []), ok_rev, "yellow")
    assert not pipe._can_local_auto_merge(RiskResult(5, "red", []), ok_rev, "yellow")
    assert not pipe._can_local_auto_merge(RiskResult(3, "yellow", []), bad_rev, "yellow")
    assert not pipe._can_local_auto_merge(RiskResult(1, "green", []), unavail, "yellow")


def test_prompt_includes_verify_and_revision(backlog, policy):
    pr = backlog.get("PR-00")
    p = build_implementer_prompt(pr, "## PR-00: spec", policy, feedback="fix X", revision=True)
    assert "--collect-only" in p and "REVISION" in p and "fix X" in p
