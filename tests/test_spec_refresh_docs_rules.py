"""Spec refresh (spec vs current code) and living-docs rules (docs kept true in the same PR)."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path

from tools.foreman import agents, docs_rules, proc, spec_refresh
from tools.foreman.backlog import Backlog, RoadmapPR, extract_spec
from tools.foreman.config import Gate
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.progress import AgentStream
from tools.foreman.risk import ReviewVerdict

SPEC = """## PR-20: Remove the video compression race (R11)
**Problem.** [scraper.py](../app/services/scraper.py) `KanbanScraper.process_ticket` starts `task_pre` with
`asyncio.create_task`; see also `gone_helper` and [old.py](../app/services/old.py). Flag `STRICT_TICKET_STATUS`.

**Changes**
- Compress synchronously, reuse `run_cmd` from `app/utils/proc.py`.

**Verification**
- Unit test: the call order is Extract → Compress → VSL.
- Golden tests unchanged.
"""


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# ------------------------------------------------------------------ references and context
def test_references_finds_paths_and_symbols():
    paths, symbols = spec_refresh.references(SPEC)
    assert paths[:2] == ["app/services/scraper.py", "app/services/old.py"] and "app/utils/proc.py" in paths
    assert {"KanbanScraper.process_ticket", "task_pre", "asyncio.create_task", "gone_helper", "run_cmd",
            "STRICT_TICKET_STATUS"} <= set(symbols)


def test_build_context_shows_current_code_and_what_is_gone(tmp_path):
    (tmp_path / "app/services").mkdir(parents=True)
    (tmp_path / "app/utils").mkdir(parents=True)
    (tmp_path / "app/services/scraper.py").write_text(
        "class KanbanScraper:\n    async def process_ticket(self, tid):\n        return await go(tid)\n")
    (tmp_path / "app/utils/proc.py").write_text("async def run_cmd(cmd, timeout):\n    return 0\n")
    tracked = ["app/services/scraper.py", "app/utils/proc.py"]
    ctx = spec_refresh.build_context(SPEC, tmp_path, tracked)
    assert "async def process_ticket(self, tid):" in ctx and "async def run_cmd(cmd, timeout):" in ctx
    assert "`app/services/old.py` → **does not exist**" in ctx
    missing = ctx.split("appear nowhere in the code")[1]
    assert "`gone_helper`" in missing and "`STRICT_TICKET_STATUS`" in missing


def test_build_context_resolves_moved_file_by_name(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/scraper.py").write_text("def x():\n    pass\n")
    ctx = spec_refresh.build_context("see [s](../app/scraper.py)", tmp_path, ["pkg/scraper.py"])
    assert "`app/scraper.py` → `pkg/scraper.py` (moved, or referenced by name)" in ctx


def test_names_used_in_code_class_fields_and_module_names_are_not_missing(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/config.py").write_text("class ScraperSettings:\n    session_token: str = ''\n")
    (tmp_path / "app/llm_pipeline.py").write_text("import asyncio\n\ndef go():\n    t = asyncio.create_task(x())\n")
    spec = ("`ScraperSettings.session_token`, `llm_pipeline`, `asyncio.create_task`, `video.mp4`, "
            "`ScriptSanitizer`, `brand_new_flag`")
    ctx = spec_refresh.build_context(spec, tmp_path, ["app/config.py", "app/llm_pipeline.py"])
    assert "session_token: str = ''" in ctx  # class field found as a definition
    assert "`llm_pipeline` → `app/llm_pipeline.py`" in ctx  # module name resolved to its file
    missing = ctx.split("appear nowhere in the code")[1].split("###")[0]
    assert "`ScriptSanitizer`" in missing and "`brand_new_flag`" in missing
    assert "create_task" not in missing and "video.mp4" not in missing


def test_dependency_notes(policy, tmp_path):
    (tmp_path / "docs/changes").mkdir(parents=True)
    (tmp_path / "docs/changes/PR-17.md").write_text("# PR-17: golden tests\nadded tests/golden")
    pr = RoadmapPR("PR-20", "x", 4, 3, "safe", depends_on=("PR-17", "PR-04"))
    notes = spec_refresh.dependency_notes(policy, pr, tmp_path)
    assert "PR-17: golden tests" in notes


# ------------------------------------------------------------------ guard rails
def test_validate_accepts_reworded_spec_with_same_verification():
    new = SPEC.replace("starts `task_pre`", "starts `task_pre` and `task_post`")
    assert spec_refresh.validate(SPEC, new) == []


def test_validate_rejects_changed_acceptance_criteria_heading_growth_and_line_links():
    assert any("Verification" in p for p in spec_refresh.validate(SPEC, SPEC.replace("Golden tests unchanged.", "")))
    assert any("heading" in p for p in spec_refresh.validate(SPEC, SPEC.replace("(R11)", "(R11, R12)")))
    assert any("grew" in p for p in spec_refresh.validate(SPEC, SPEC + "x" * 10000))
    assert any("line-number" in p for p in spec_refresh.validate(SPEC, SPEC.replace("scraper.py)", "scraper.py#L10)")))
    assert spec_refresh.validate(SPEC, "  ") == ["empty spec"]


def test_verification_found_in_every_real_spec_format(policy, backlog):
    md = policy.roadmap_md.read_text(encoding="utf-8")
    for pr_id in ("PR-05", "PR-20", "PR-24", "PR-25"):  # "**Verification**" block and "- **Verification:**" bullet
        assert spec_refresh.verification(extract_spec(md, pr_id)), pr_id


def test_parse_and_effective():
    env = {"structured_output": {"status": "updated", "spec": "## PR-20: x\nnew", "changes": ["renamed f → g"],
                                 "questions": []}}
    r = spec_refresh.parse(env)
    assert r.status == "updated" and "renamed f → g" in r.effective("old") and r.effective("old").startswith("## PR-20")
    assert spec_refresh.parse({"response": 'text {"status": "current", "spec": "", "changes": [], "questions": []}'}
                              ).status == "current"
    assert spec_refresh.parse({"response": "no json"}).status == "unavailable"
    assert spec_refresh.parse(None).status == "unavailable"
    assert spec_refresh.SpecRefresh("current").effective("old") == "old"


def test_refresher_unavailable_without_agy(policy, tmp_path):
    pr = RoadmapPR("PR-20", "x", 4, 3, "safe")
    r, usage = agents.run_spec_refresh(pr, SPEC, "ctx", "notes", policy, tmp_path, tmp_path / "l.log")
    assert r.status == "unavailable" and usage is None


def test_refresh_prompt_contains_inputs(policy):
    pr = RoadmapPR("PR-20", "Remove race", 4, 3, "safe")
    prompt = agents.build_spec_refresh_prompt(pr, SPEC, "CODE-CTX", "DEP-NOTES", policy)
    assert "CODE-CTX" in prompt and "DEP-NOTES" in prompt and "VERBATIM" in prompt
    assert "docs/TECH_DEBT_ROADMAP.md" in prompt and "## PR-20: …" in prompt


# ------------------------------------------------------------------ docs rules
DIFF_CONFIG = """diff --git a/app/core/config.py b/app/core/config.py
--- a/app/core/config.py
+++ b/app/core/config.py
@@ -1,2 +1,3 @@
 class S:
+    new_timeout: float = 30.0
diff --git a/app/services/new_mod.py b/app/services/new_mod.py
new file mode 100644
--- /dev/null
+++ b/app/services/new_mod.py
@@ -0,0 +1 @@
+x = 1
"""
STATUS = "M\tapp/core/config.py\nA\tapp/services/new_mod.py\nA\tapp/services/__init__.py\n"


def test_docs_rules_fire_on_new_setting_and_new_module(policy):
    found = {v.rule.name: v for v in docs_rules.check(policy, DIFF_CONFIG, STATUS)}
    assert set(found) == {"new-setting", "new-module"}
    assert found["new-module"].files == ("app/services/new_mod.py",)  # __init__.py is excluded
    assert ".env.sample" in found["new-setting"].text()


def test_docs_rules_satisfied_or_exempt(policy):
    ok = DIFF_CONFIG + "diff --git a/.env.sample b/.env.sample\n+NEW_TIMEOUT=30\n"
    ok += "diff --git a/docs/ARCHITECTURE.md b/docs/ARCHITECTURE.md\n+| new_mod |\n"
    assert docs_rules.check(policy, ok, STATUS) == []
    assert docs_rules.check(policy, DIFF_CONFIG, STATUS, exempt=("new-setting", "new-module")) == []


def test_changing_an_existing_setting_value_is_not_a_new_setting(policy):
    diff = ("diff --git a/app/core/config.py b/app/core/config.py\n--- a/x\n+++ b/x\n"
            "-    agy_timeout: float = 300.0\n+    agy_timeout: float = 600.0\n")
    # the rule is about added settings lines; a changed default is an added line too, so it asks for .env.sample:
    assert [v.rule.name for v in docs_rules.check(policy, diff, "M\tapp/core/config.py")] == ["new-setting"]
    body = "        timeout: float = 5.0"  # a local annotated variable inside a method is not a setting
    diff2 = f"diff --git a/app/core/config.py b/app/core/config.py\n+{body}\n"
    assert docs_rules.check(policy, diff2, "M\tapp/core/config.py") == []


def test_living_docs_are_editable_but_env_stays_forbidden(policy):
    d = analyze([FileChange(".env.sample", 3, 0), FileChange(".env", 1, 0), FileChange("README.md", 1, 0)], policy)
    assert d.forbidden == [".env"]


def test_implementer_and_reviewer_prompts_mention_living_docs(policy):
    pr = RoadmapPR("PR-20", "x", 4, 3, "safe")
    impl = agents.build_implementer_prompt(pr, SPEC, policy)
    assert "## Documentation (part of the change)" in impl and "`.env.sample`" in impl and "new-setting" in impl
    assert "## Specification (from docs/TECH_DEBT_ROADMAP.md)" in impl
    rev, _ = agents.build_reviewer_prompt(pr, SPEC, "+x", 1000, living_docs="`docs/ARCHITECTURE.md`")
    assert "`docs_updated`" in rev and "`docs/ARCHITECTURE.md`" in rev


def test_failed_docs_item_is_minor_and_does_not_block_approval():
    checklist = {k: {"ok": True, "evidence": "ok"} for k in agents.CHECKLIST}
    checklist["docs_updated"] = {"ok": False, "evidence": "ARCHITECTURE.md does not list new_mod"}
    out = json.dumps({"structured_output": {"approve": True, "checklist": checklist, "concerns": [], "summary": "s"}})
    v = agents.parse_review(out, reviewer="r")
    assert v.approve and [i.severity for i in v.issues] == ["minor"] and "docs_updated" in v.issues[0].problem


def test_backlog_reads_docs_exempt(tmp_path):
    f = tmp_path / "r.yaml"
    f.write_text("prs:\n  - {id: PR-01, title: t, impact: 1, effort: 1, change_type: safe, docs_exempt: [new-module]}\n")
    assert Backlog.load(f).get("PR-01").docs_exempt == ("new-module",)


# ------------------------------------------------------------------ pipeline
def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "app/core").mkdir(parents=True)
    (repo / "tests").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "app/core/config.py").write_text("class S:\n    a: int = 1\n")
    (repo / ".env.sample").write_text("A=1\n")
    (repo / "tests/test_a.py").write_text("def test_a():\n    assert 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def _pipe(policy, repo, tmp_path, refresh=True):
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.state import State

    pol = replace(policy, repo_root=repo, work_dir=tmp_path / "wd", gates=(Gate("ok", "true"),),
                  reviewer=replace(policy.reviewer, second_model=None),
                  docs={k: v for k, v in policy.docs.items() if k in ("living", "rules")},
                  spec_refresh=policy.spec_refresh if refresh else None)
    backlog = Backlog([RoadmapPR("PR-20", "Remove race", 4, 3, "safe")])
    return Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))


def _fake_agents(monkeypatch, refresh_result, attempts: list):
    seen = {"impl_specs": [], "review_specs": [], "refresh_calls": 0, "feedback": []}

    def refresher(pr, spec, context, notes, policy, wt, log_path):
        seen["refresh_calls"] += 1
        return refresh_result, {"total_tokens": 7}

    def implementer(pr, spec, policy, wt, log_path, feedback=None, revision=False):
        seen["impl_specs"].append(spec)
        seen["feedback"].append(feedback or "")
        attempts.pop(0)(wt)
        stream = AgentStream("implementer", pr.id, wt)
        stream.response = "did the thing"
        return proc.ProcResult(0, ""), {"total_tokens": 5}, stream

    def reviewer(pr, spec, diff, policy, wt, log_path, context="", checks="", model=None):
        seen["review_specs"].append(spec)
        return ReviewVerdict(True, reviewers=["fake"]), {"total_tokens": 3}

    monkeypatch.setattr(agents, "run_spec_refresh", refresher)
    monkeypatch.setattr(agents, "run_implementer", implementer)
    monkeypatch.setattr(agents, "run_reviewer", reviewer)
    monkeypatch.setattr("tools.foreman.pipeline.Pipeline.spec", lambda self, pr: SPEC)
    return seen


def _honest(wt):
    (wt / "app/core/config.py").write_text("class S:\n    a: int = 1\n")
    (wt / "tests/test_b.py").write_text("def test_b():\n    assert 2\n")


def test_refreshed_spec_reaches_implementer_and_reviewer(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    new = SPEC.replace("starts `task_pre`", "starts `task_pre` and `task_post`")
    seen = _fake_agents(monkeypatch, spec_refresh.SpecRefresh("updated", new, ["task_post exists too"]), [_honest])
    out = pipe.run(pipe.backlog.get("PR-20"), force=True)
    assert out.status == "awaiting_approval", out.message
    assert "`task_post`" in seen["impl_specs"][0] and "task_post exists too" in seen["impl_specs"][0]
    assert seen["review_specs"][0] == seen["impl_specs"][0]
    st = pipe.state.get("PR-20")
    assert st["spec_refresh"]["status"] == "updated" and st["implementer_summary"] == "did the thing"
    assert st["tokens"]["spec-refresh"]["total_tokens"] == 7
    report = Path(st["report"]).read_text()
    assert "## Spec refresh: updated" in report and "PR-20-spec.md" in report


def test_refresh_that_changes_verification_is_discarded(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    bad = SPEC.replace("- Golden tests unchanged.\n", "")
    seen = _fake_agents(monkeypatch, spec_refresh.SpecRefresh("updated", bad, ["simplified"]), [_honest])
    pipe.run(pipe.backlog.get("PR-20"), force=True)
    assert seen["impl_specs"][0] == SPEC
    assert pipe.state.get("PR-20")["spec_refresh"]["status"] == "rejected"


def test_obsolete_spec_stops_before_the_implementer(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    seen = _fake_agents(monkeypatch, spec_refresh.SpecRefresh("obsolete", changes=["already compressed synchronously"]),
                        [_honest])
    pr = pipe.backlog.get("PR-20")
    out = pipe.run(pr, force=False)
    assert out.status == "blocked" and "already compressed synchronously" in out.message
    assert seen["impl_specs"] == [] and not _git(repo, "branch", "--list", pr.branch)


def test_no_refresh_flag_and_unconfigured_refresh_skip_the_agent(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path)
    seen = _fake_agents(monkeypatch, spec_refresh.SpecRefresh("updated", SPEC + "x"), [_honest])
    pipe.run(pipe.backlog.get("PR-20"), force=True, no_refresh=True)
    assert seen["refresh_calls"] == 0 and seen["impl_specs"] == [SPEC]


def test_docs_rule_violation_is_fed_back_and_fixed_in_the_loop(policy, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path, refresh=False)

    def lazy(wt):  # adds a setting, forgets .env.sample
        (wt / "app/core/config.py").write_text("class S:\n    a: int = 1\n    b_timeout: float = 5.0\n")
        (wt / "tests/test_b.py").write_text("def test_b():\n    assert 2\n")

    def fixed(wt):
        (wt / ".env.sample").write_text("A=1\n# seconds\nB_TIMEOUT=5.0\n")

    seen = _fake_agents(monkeypatch, None, [lazy, fixed])
    out = pipe.run(pipe.backlog.get("PR-20"), force=True)
    assert out.status == "awaiting_approval", out.message
    assert len(seen["impl_specs"]) == 2
    assert "new-setting" in seen["feedback"][1] and ".env.sample" in seen["feedback"][1]
    assert pipe.state.get("PR-20")["attempts"] == 2
