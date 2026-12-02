"""F-10: the PR's changed tests run on the base commit; tests that pass there do not prove the change."""
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from foreman import proof
from foreman.backlog import RoadmapPR
from foreman.config import load_policy
from foreman.risk import score

PY = sys.executable


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(cwd: Path, msg: str, files: dict[str, str]) -> str:
    for rel, text in files.items():
        p = cwd / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    _git(cwd, "add", "-A")
    _git(cwd, "commit", "-qm", msg)
    return _git(cwd, "rev-parse", "HEAD")


def _project(tmp_path: Path, prove: dict | None = None) -> tuple[Path, str]:
    repo = tmp_path / "proj"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    cfg = {"base_branch": "main", "test_paths": ["tests/*", "test_*.py"], "work_dir": ".foreman"}
    if prove is not None:
        cfg["prove"] = prove
    base = _commit(repo, "base", {
        "foreman.yaml": yaml.safe_dump(cfg),
        ".gitignore": ".foreman/\n__pycache__/\n",
        "calc.py": "def add(a, b):\n    return a - b  # bug\n",
        "tests/__init__.py": "",
        "tests/test_old.py": "from calc import add\n\ndef test_zero():\n    assert add(0, 0) == 0\n",
    })
    _git(repo, "checkout", "-q", "-b", "pr")
    return repo, base


PROVE = {"cmd": f"{PY} -m pytest -q -p no:cacheprovider {{files}}", "timeout": 120}


def _pr(change_type: str = "safe") -> RoadmapPR:
    return RoadmapPR(id="PR-07", title="fix add", impact=3, effort=1, change_type=change_type)


def _run(repo: Path, base: str, pr: RoadmapPR | None = None) -> proof.Proof:
    policy = load_policy(repo)
    policy.worktrees_dir.mkdir(parents=True, exist_ok=True)
    return proof.run(policy, repo, repo, base, pr or _pr())


def test_a_test_that_fails_on_base_proves_the_change(tmp_path):
    repo, base = _project(tmp_path, PROVE)
    _commit(repo, "fix", {
        "calc.py": "def add(a, b):\n    return a + b\n",
        "tests/test_add.py": "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
    })
    p = _run(repo, base)
    assert p.status == proof.PROVES
    assert p.modules == ["tests/test_add.py"]
    assert any("test_add" in t for t in p.failing) and p.total == 1
    assert "depend on the change" in p.line()
    # the base worktree is gone again
    assert not list((repo / ".foreman" / "worktrees").iterdir())
    assert "prove" not in _git(repo, "worktree", "list")


def test_tests_that_pass_on_base_prove_nothing_and_cost_points(tmp_path):
    repo, base = _project(tmp_path, PROVE)
    _commit(repo, "fix", {
        "calc.py": "def add(a, b):\n    return a + b\n",
        "tests/test_add.py": "from calc import add\n\ndef test_add():\n    assert add(0, 0) == 0\n",  # true on base too
    })
    p = _run(repo, base)
    assert p.status == proof.PROVES_NOTHING and p.total == 1
    policy = load_policy(repo)
    plain = score(_pr(), policy)
    flagged = score(_pr(), policy, tests_prove_nothing=True)
    assert flagged.score == plain.score + 2
    assert any("do not prove it" in r for r in flagged.reasons)


def test_weight_comes_from_foreman_yaml(tmp_path):
    repo, _ = _project(tmp_path, PROVE)
    policy = load_policy(repo)
    policy.risk.setdefault("dynamic", {})["tests_pass_on_base"] = 5
    assert score(_pr(), policy, tests_prove_nothing=True).score == score(_pr(), policy).score + 5


def test_a_test_that_needs_new_code_cannot_run_on_base_and_proves_it(tmp_path):
    repo, base = _project(tmp_path, PROVE)
    _commit(repo, "new function", {
        "calc.py": "def add(a, b):\n    return a - b  # bug\n\n\ndef mul(a, b):\n    return a * b\n",
        "tests/test_mul.py": "from calc import mul\n\ndef test_mul():\n    assert mul(2, 3) == 6\n",
    })
    p = _run(repo, base)
    assert p.status == proof.PROVES


def test_changed_fixture_files_are_copied_with_the_modules(tmp_path):
    repo, base = _project(tmp_path, PROVE)
    _commit(repo, "fixture", {
        "calc.py": "def add(a, b):\n    return a + b\n",
        "tests/data/case.txt": "2 3 5\n",
        "tests/test_case.py": (
            "from pathlib import Path\nfrom calc import add\n\n"
            "def test_case():\n"
            "    a, b, c = map(int, (Path(__file__).parent / 'data' / 'case.txt').read_text().split())\n"
            "    assert add(a, b) == c\n"),
    })
    p = _run(repo, base)
    assert p.modules == ["tests/test_case.py"]  # the fixture is copied, not run
    assert p.status == proof.PROVES and any("test_case" in t for t in p.failing)


@pytest.mark.parametrize("change_type", ["architecture", "docs", "tests_only"])
def test_refactors_and_docs_are_skipped(tmp_path, change_type):
    repo, base = _project(tmp_path, PROVE)
    _commit(repo, "x", {"tests/test_add.py": "def test_x():\n    assert True\n"})
    p = _run(repo, base, _pr(change_type))
    assert p.status == proof.SKIPPED and change_type in p.detail


def test_not_configured_or_no_test_modules_is_skipped(tmp_path):
    repo, base = _project(tmp_path, None)
    _commit(repo, "x", {"tests/test_add.py": "def test_x():\n    assert True\n"})
    assert _run(repo, base).status == proof.SKIPPED

    repo2, base2 = _project(tmp_path / "two", PROVE)
    _commit(repo2, "code only", {"calc.py": "def add(a, b):\n    return a + b\n", "tests/data/x.txt": "1\n"})
    p = _run(repo2, base2)
    assert p.status == proof.SKIPPED and "no added or changed test modules" in p.detail


def test_deleted_tests_are_not_run(tmp_path):
    repo, base = _project(tmp_path, PROVE)
    (repo / "tests" / "test_old.py").unlink()
    _commit(repo, "drop", {"calc.py": "def add(a, b):\n    return a + b\n"})
    assert _run(repo, base).status == proof.SKIPPED


def test_a_module_without_tests_is_inconclusive(tmp_path):
    repo, base = _project(tmp_path, PROVE)
    _commit(repo, "empty", {"tests/test_empty.py": "X = 1\n"})
    p = _run(repo, base)
    assert p.status == proof.INCONCLUSIVE
    assert "no tests collected" in p.detail


def test_review_checks_and_report_mention_the_proof(tmp_path):
    from foreman.backlog import Backlog
    from foreman.pipeline import Pipeline, Tokens
    from foreman.risk import RiskResult
    from foreman.state import State

    repo, _ = _project(tmp_path, PROVE)
    (repo / "docs").mkdir()
    (repo / "docs/roadmap.yaml").write_text("prs: []\n")
    policy = load_policy(repo)
    p = Pipeline(policy, Backlog.load(policy.roadmap_yaml), State(tmp_path / "state.json"))
    p.last_proof = proof.Proof(proof.PROVES_NOTHING, "1 pass", ["tests/test_add.py"], total=1)
    checks = p.review_checks(_pr())
    assert "PASS on base" in checks and "run by the orchestrator" in checks
    report = p.write_report(_pr(), RiskResult(3, "yellow", []), None, None, 1, [], Tokens()).read_text()
    assert "## Tests vs base: proves_nothing" in report and "`tests/test_add.py`" in report

    p.last_proof = proof.Proof(proof.SKIPPED, "not configured")
    assert "tests vs base" not in p.review_checks(_pr())
