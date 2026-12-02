"""foreman as a standalone tool: which project it works on, and the project's own review context."""
from pathlib import Path

import pytest

from foreman import cli
from foreman.config import load_policy


def _project(root: Path, **extra) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    lines = ["base_branch: main"] + [f"{k}: {v}" for k, v in extra.items()]
    (root / "foreman.yaml").write_text("\n".join(lines) + "\n")
    return root


def test_finds_the_nearest_foreman_yaml_upwards(tmp_path, monkeypatch):
    monkeypatch.delenv("FOREMAN_REPO", raising=False)
    proj = _project(tmp_path / "proj")
    deep = proj / "app" / "services"
    deep.mkdir(parents=True)
    assert cli.find_repo(start=deep) == proj.resolve()


def test_explicit_repo_wins_over_env_and_cwd(tmp_path, monkeypatch):
    a, b = _project(tmp_path / "a"), _project(tmp_path / "b")
    monkeypatch.setenv("FOREMAN_REPO", str(b))
    assert cli.find_repo(str(a), start=b) == a.resolve()
    assert cli.find_repo(None, start=a) == b.resolve()


def test_no_project_is_a_clear_error(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("FOREMAN_REPO", raising=False)
    with pytest.raises(FileNotFoundError, match="no foreman.yaml"):
        cli.find_repo(start=tmp_path)
    with pytest.raises(FileNotFoundError, match="not a foreman project"):
        cli.find_repo(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["status"]) == 2
    assert "no foreman.yaml" in capsys.readouterr().err


def test_cli_uses_the_repo_flag(tmp_path, monkeypatch):
    proj = _project(tmp_path / "proj")
    seen = {}

    class P:
        pass

    def setup(repo):
        seen["repo"] = repo
        p = P()
        p.policy = load_policy(repo)
        return p

    monkeypatch.setattr(cli, "_setup", setup)
    monkeypatch.setitem(cli.COMMANDS, "status", lambda p, args: 0)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--repo", str(proj), "status"]) == 0
    assert seen["repo"] == proj.resolve()


def test_project_context_goes_into_the_reviewer_prompt(tmp_path):
    from foreman import agents
    from foreman.backlog import RoadmapPR

    proj = _project(tmp_path / "proj", context_file="docs/foreman-context.md")
    (proj / "docs").mkdir()
    (proj / "docs/foreman-context.md").write_text("Output: landing pages; a ticket must never end ok silently.\n")
    policy = load_policy(proj)
    assert "landing pages" in policy.project_context

    pr = RoadmapPR(id="PR-01", title="t", impact=1, effort=1, change_type="safe")
    prompt, _ = agents.build_reviewer_prompt(pr, "spec", "+x", 1000, project_context=policy.project_context)
    assert "BEGIN PROJECT CONTEXT" in prompt and "landing pages" in prompt


def test_without_context_file_the_prompt_says_so(tmp_path):
    from foreman import agents
    from foreman.backlog import RoadmapPR

    policy = load_policy(_project(tmp_path / "proj"))
    assert policy.project_context == ""
    pr = RoadmapPR(id="PR-01", title="t", impact=1, effort=1, change_type="safe")
    prompt, _ = agents.build_reviewer_prompt(pr, "spec", "+x", 1000)
    assert "no project context configured" in prompt
