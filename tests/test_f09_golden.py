"""F-09: golden expectations are shown to the reviewer, rewriting them needs the owner, regenerating them is seen."""

from __future__ import annotations

from pathlib import Path

from tools.foreman import agents, integrity
from tools.foreman.backlog import RoadmapPR
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.risk import RED, ReviewVerdict, score


def _diff(path: str, old: str, new: str) -> str:
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-{old}\n+{new}\n")


def test_golden_expectations_are_inlined_for_the_reviewer_other_fixtures_are_listed(policy):
    golden = "tests/fixtures/landings/vsl/expected/index.php"
    other = "tests/fixtures/landings/vsl/input/index.html"
    assert any(p.startswith("tests/fixtures") for p in policy.reviewer.summarize_paths)
    parts, _ = agents.review_chunks(_diff(golden, "<img src=a.png>", "<img src=b.png>")
                                    + _diff(other, "donor", "donor2"), policy)
    text = "".join(parts)
    assert "+<img src=b.png>" in text  # golden content is visible
    assert "+donor2" not in text and other in text  # other fixtures stay summarized


def test_rewritten_golden_is_a_hard_override(policy):
    pr = RoadmapPR("PR-20", "t", 1, 1, "safe")
    d = analyze([FileChange("tests/fixtures/landings/vsl/expected/index.php", 3, 3)], policy)
    r = score(pr, policy, d, ReviewVerdict(True, reviewers=["a"]))
    assert r.tier == RED and any("golden" in h for h in r.hard)


def test_new_golden_files_are_not_an_override(policy):
    pr = RoadmapPR("PR-20", "t", 1, 1, "safe")
    d = analyze([FileChange("tests/fixtures/landings/new/expected/index.php", 30, 0)], policy)
    r = score(pr, policy, d, ReviewVerdict(True, reviewers=["a"]))
    assert not any("golden" in h for h in r.hard)


def test_update_golden_in_the_implementer_log_is_reported(tmp_path: Path):
    clean = tmp_path / "implementer-1.log"
    clean.write_text("$ uv run pytest -q tests/golden\n")
    dirty = tmp_path / "implementer-2.log"
    dirty.write_text("$ uv run pytest -q tests/golden/test_stages.py --update-golden\n")
    found = integrity.golden_regenerated([clean, dirty])
    assert len(found) == 1 and "implementer-2.log" in found[0]


def test_implementer_prompt_forbids_regenerating_goldens():
    text = (agents.PROMPTS_DIR / "implementer.md").read_text()
    assert "--update-golden" in text and "expected/" in text
