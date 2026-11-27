"""Lessons from PR-17: git-ignored fixtures, fixture-heavy diffs, overrides always listed, secret scan."""

import subprocess
from dataclasses import replace
from pathlib import Path

from tools.foreman import agents, integrity
from tools.foreman.config import Gate
from tools.foreman.diffstat import FileChange, analyze
from tools.foreman.risk import RED, Issue, ReviewVerdict, score


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


# ------------------------------------------------------------------ secrets
def _diff(path: str, *lines: str) -> str:
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n" + "".join(f"+{l}\n" for l in lines)


def test_secret_scan_finds_real_looking_secrets():
    d = _diff("app/x.py",
              'API_KEY = "sk-ant-abcdefghijklmnopqrstuvwxyz123456"',
              'token = "8f3k2j4h5g6f7d8s9a0q1w2e3r"',
              "aws = 'AKIAABCDEFGHIJKLMNOP'",
              "-----BEGIN RSA PRIVATE KEY-----")
    text = "\n".join(integrity.scan_secrets(d))
    assert "OpenAI/Anthropic key" in text and "AWS access key" in text and "private key" in text
    assert "credential assignment" in text


def test_secret_scan_ignores_redacted_and_placeholders():
    d = _diff("tests/fixtures/landings/vsl/input/order.php",
              "$token = ''; // REDACTED",
              "$api_key = 'REDACTED_REDACTED';",
              'password = "changeme-changeme"',
              "contact: noreply@example.com")
    assert integrity.scan_secrets(d, ("tests/fixtures/*",)) == []


def test_emails_flagged_only_in_data_paths():
    line = "Write to ivan.petrenko@gmail.com"
    assert integrity.scan_secrets(_diff("tests/fixtures/a/index.html", line), ("tests/fixtures/*",))
    assert integrity.scan_secrets(_diff("app/mailer.py", line), ("tests/fixtures/*",)) == []


def test_secret_findings_force_red_and_are_listed(policy):
    pr = replace(__import__("tools.foreman.backlog", fromlist=["RoadmapPR"]).RoadmapPR(
        id="PR-05", title="x", impact=1, effort=1, change_type="tests_only"))
    d = analyze([FileChange("tests/t.py", 3, 0)], policy)
    r = score(pr, policy, d, ReviewVerdict(True), secret_findings=["tests/t.py: 1 x JWT"])
    assert r.tier == RED and "secrets: tests/t.py: 1 x JWT" in r.reasons


def test_all_overrides_are_listed_even_when_already_red(policy, backlog):
    pr = backlog.get("PR-17")
    d = analyze([FileChange("tests/conftest.py", 9, 0), FileChange("tests/golden/test_stages.py", 300, 0)], policy)
    rev = ReviewVerdict(False, issues=[Issue("blocker", "missing fixture dir")])
    r = score(pr, policy, d, rev)
    text = "\n".join(r.reasons)
    assert r.tier == RED and "reviewer reported a blocker" in text and "human-only paths" in text


# ------------------------------------------------------------------ ignored files
def test_ignored_new_files_filters_caches():
    listing = ".venv/\ntests/__pycache__/\n.pytest_cache/\ntests/fixtures/landings/vsl/ticket_assets/\nx.log\n"
    assert integrity.ignored_new_files(listing) == ["tests/fixtures/landings/vsl/ticket_assets/"]


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text("ticket_*/\n__pycache__/\n")
    (repo / "tests").mkdir()
    (repo / "tests/test_a.py").write_text("def test_one():\n    assert 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def test_pr17_scenario_ignored_fixture_dir_is_caught_and_fed_back(policy, backlog, tmp_path, monkeypatch):
    """Attempt 1 puts fixtures in a git-ignored ticket_assets/ (as PR-17 did); attempt 2 renames it."""
    from tools.foreman import proc
    from tools.foreman.pipeline import Pipeline
    from tools.foreman.progress import AgentStream
    from tools.foreman.state import State

    repo = _repo(tmp_path)
    pol = replace(policy, repo_root=repo, work_dir=tmp_path / "wd", gates=(Gate("ok", "true"),),
                  reviewer=replace(policy.reviewer, second_model=None))
    pipe = Pipeline(pol, backlog, State(tmp_path / "wd" / "state.json"))
    feedbacks = []

    def implementer(pr_, spec, policy, wt, log_path, feedback=None, revision=False):
        feedbacks.append(feedback or "")
        fx = wt / "tests/fixtures/vsl"
        if "git-ignored" in (feedback or ""):
            (fx / "ticket_assets/a.png").rename(fx / "md5_pairs_a.png")
            (fx / "ticket_assets").rmdir()
        else:
            (fx / "ticket_assets").mkdir(parents=True)
            (fx / "ticket_assets/a.png").write_bytes(b"png")
            (wt / "tests/test_golden.py").write_text("def test_g():\n    assert 1\n")
        return proc.ProcResult(0, ""), {"total_tokens": 1}, AgentStream("implementer", pr_.id, wt)

    monkeypatch.setattr(agents, "run_implementer", implementer)
    monkeypatch.setattr(agents, "run_reviewer", lambda *a, **k: (ReviewVerdict(True, reviewers=["fake"]), None))
    out = pipe.run(replace(backlog.get("PR-17"), verify=()), force=True)

    assert len(feedbacks) == 2 and "ticket_assets" in feedbacks[1] and "do not edit .gitignore" in feedbacks[1]
    assert out.status == "awaiting_approval", out.message
    files = _git(repo, "ls-tree", "-r", "--name-only", backlog.get("PR-17").branch)
    assert "tests/fixtures/vsl/md5_pairs_a.png" in files


def test_gitignore_is_human_only(policy):
    assert analyze([FileChange(".gitignore", 1, 0)], policy).human == [".gitignore"]


# ------------------------------------------------------------------ reviewer diff
def test_review_diff_lists_fixtures_and_splits_huge_files(policy):
    """Since F-08 a huge file is split into parts that are all reviewed, not capped."""
    pol = replace(policy, reviewer=replace(policy.reviewer, max_file_diff_chars=500))
    diff = (_diff("tests/golden/test_stages.py", "def test_x():", "    assert run() == expected")
            + _diff("tests/fixtures/landings/vsl/input/index.html", *["<p>x</p>"] * 2000)
            + _diff("app/big.py", *[f"x{i} = {i}" for i in range(500)]))
    parts, incomplete = agents.review_chunks(diff, pol)
    shown = "".join(parts)
    assert incomplete is None
    assert "def test_x" in shown
    assert "<p>x</p>" not in shown and "tests/fixtures/landings/vsl/input/index.html (+2000 -0)" in shown
    assert "capped" not in shown and all(f"x{i} = {i}" in shown for i in range(500))
