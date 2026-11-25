"""foreman drift (docs/foreman/F-01-drift.md): desired vs actual state, read-only, no secrets in the output."""

import hashlib
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tools.foreman import drift
from tools.foreman.backlog import Backlog
from tools.foreman.config import load_policy

ROADMAP = {
    "prs": [
        {"id": "PR-01", "title": "shadow guard", "impact": 4, "effort": 1, "change_type": "shadow"},
        {"id": "PR-01b", "title": "enforce guard", "impact": 4, "effort": 1, "change_type": "enforce",
         "depends_on": ["PR-01"], "soak_days": 7, "manual_only": True, "spec": "PR-01"},
        {"id": "PR-02", "title": "retries", "impact": 4, "effort": 2, "change_type": "flag",
         "dormant": "RETRY_ENABLED=false"},
        {"id": "PR-03", "title": "later fix", "impact": 3, "effort": 1, "change_type": "safe"},
    ]
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, msg: str, files: dict[str, str]) -> str:
    for name, text in files.items():
        f = repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


def _tag(repo: Path, name: str) -> None:
    _git(repo, "tag", "-a", name, "-m", name)


def _write_config(dev: Path, **drift_cfg) -> None:
    cfg = {
        "base_branch": "main",
        "roadmap_yaml": "docs/roadmap.yaml",
        "roadmap_md": "docs/R.md",
        "soak_from": "release",
        "drift": {
            "prod_path": "../prod",
            "code_paths": ["app/", "scripts/"],
            "env_docs": [".env.sample", "docs/DEPLOY.md"],
            "expect_env": {"DEPLOY_ROLE": "production"},
            "undeployed_days": 3,
            **drift_cfg,
        },
    }
    (dev / "foreman.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))


@pytest.fixture
def project(tmp_path):
    """dev repo with PR-01 and PR-02 merged and released in rel-1; prod is a clone checked out at rel-1."""
    dev = tmp_path / "dev"
    dev.mkdir()
    _git(dev, "init", "-q", "-b", "main")
    _git(dev, "config", "user.email", "t@t")
    _git(dev, "config", "user.name", "t")
    (dev / "docs").mkdir()
    (dev / "docs" / "roadmap.yaml").write_text(yaml.safe_dump(ROADMAP, sort_keys=False))
    (dev / "docs" / "R.md").write_text("## PR-01: x\n## PR-02: y\n## PR-03: z\n")
    (dev / "docs" / "DEPLOY.md").write_text("Set QUEUE_HOURS in production. See [R](./R.md).\n")
    (dev / ".env.sample").write_text("DEPLOY_ROLE=\nSECRET_TOKEN=\n# QUEUE_HOURS=10-17\nFFMPEG_TIMEOUT=600\n")
    (dev / "README.md").write_text("[deploy](docs/DEPLOY.md) [roadmap](docs/R.md)\n")
    _write_config(dev)
    base = _commit(dev, "base", {"app/main.py": "print(1)\n"})
    _commit(dev, "PR-01: guard\n\nForeman-PR: PR-01", {"app/guard.py": "x = 1\n"})
    _commit(dev, "PR-02: retries\n\nForeman-PR: PR-02", {"app/retry.py": "y = 1\n"})
    _tag(dev, "rel-2026-11-20-1")
    prod = tmp_path / "prod"
    _git(tmp_path, "clone", "-q", str(dev), str(prod))
    _git(prod, "checkout", "-q", "rel-2026-11-20-1")
    (prod / ".env").write_text("DEPLOY_ROLE=production\nSECRET_TOKEN=abc123secret\nQUEUE_HOURS=10-17\n")
    # history before drift existed is not drift
    _write_config(dev, manual_since=_git(dev, "rev-parse", "HEAD"))
    _commit(dev, "chore: drift config\n\nForeman-Manual: test setup", {"foreman.yaml": (dev / "foreman.yaml").read_text()})
    assert base
    return dev, prod


def _run(dev: Path, now: datetime | None = None, **kw) -> drift.Report:
    policy = load_policy(dev)
    return drift.run(policy, Backlog.load(policy.roadmap_yaml), now=now, **kw)


def _ids(report: drift.Report, severity: str | None = None) -> set[str]:
    return {f.id for f in report.findings if severity is None or f.severity == severity}


def test_clean_production_has_no_red_or_warn(project):
    dev, _prod = project
    r = _run(dev)
    assert _ids(r, "red") == set() and _ids(r, "warn") == set(), r.findings
    assert r.exit_code == 0
    assert r.prod_tags == ["rel-2026-11-20-1"]
    assert "flag:dormant:PR-02" in _ids(r, "info")
    assert "soak:waiting:PR-01b" in _ids(r, "info")


def test_untagged_and_edited_production_is_red(project):
    dev, prod = project
    _git(prod, "fetch", "-q")
    _git(prod, "checkout", "-q", "origin/main")   # main has a commit after the tag
    (prod / "app" / "main.py").write_text("print('hotfix')\n")
    r = _run(dev)
    assert {"prod:untagged", "prod:dirty"} <= _ids(r, "red")
    assert r.exit_code == 1
    dirty = next(f for f in r.findings if f.id == "prod:dirty")
    assert "app/main.py" in dirty.detail


def test_new_release_not_deployed_and_waiting_pr(project):
    dev, _prod = project
    _commit(dev, "PR-03: fix\n\nForeman-PR: PR-03", {"app/fix.py": "z = 1\n"})
    _tag(dev, "rel-2026-11-21-1")
    r = _run(dev)
    assert "prod:not-deployed:rel-2026-11-21-1" in _ids(r, "warn")
    assert "prod:waiting:PR-03" not in _ids(r)  # merged just now
    later = datetime.now(timezone.utc) + timedelta(days=5)
    assert "prod:waiting:PR-03" in _ids(_run(dev, now=later), "warn")
    behind = next(f for f in r.findings if f.id == "prod:behind")
    assert "1 touch code paths" in behind.title


def test_manual_commits_without_trailer_are_reported(project):
    dev, _prod = project
    sha = _commit(dev, "fix: quick hotfix", {"app/main.py": "print(2)\n"})
    _commit(dev, "fix: declared hotfix\n\nForeman-Manual: prod was down", {"app/main.py": "print(3)\n"})
    _commit(dev, "docs: typo", {"docs/R.md": "## PR-01: x\n## PR-02: y\n## PR-03: z!\n"})
    r = _run(dev)
    manual = {f.id for f in r.findings if f.area == "manual"}
    assert manual == {f"manual:{sha[:7]}"}


def test_env_reports_undocumented_keys_and_wrong_values_without_leaking_secrets(project):
    dev, prod = project
    (prod / ".env").write_text("DEPLOY_ROLE=staging\nSECRET_TOKEN='abc123secret'\nQUEUE_HOURS=10-17\n"
                               "export MYSTERY_FLAG=on\n")
    r = _run(dev)
    assert "env-value:DEPLOY_ROLE" in _ids(r, "red")
    assert "env-undocumented:MYSTERY_FLAG" in _ids(r, "warn")
    assert "env-undocumented:QUEUE_HOURS" not in _ids(r)   # described in DEPLOY.md
    assert "env-undocumented:SECRET_TOKEN" not in _ids(r)  # described in .env.sample
    defaults = next(f for f in r.findings if f.id == "env-defaults")
    assert defaults.detail == "FFMPEG_TIMEOUT"
    out = drift.render_text(r, show_all=True) + drift.render_json(r)
    assert "abc123secret" not in out and "=on" not in out
    assert "staging" in out  # allow-listed value is shown


def test_soak_ready_follow_up_waits_for_a_human(project):
    dev, _prod = project
    soon = datetime.now(timezone.utc) + timedelta(days=3)
    late = datetime.now(timezone.utc) + timedelta(days=8)
    assert "soak:waiting:PR-01b" in _ids(_run(dev, now=soon), "info")
    assert "soak:ready:PR-01b" in _ids(_run(dev, now=late), "warn")


def test_orphan_docs_need_a_markdown_link(project):
    dev, _prod = project
    (dev / "docs" / "lonely.md").write_text("nobody links here\n")
    (dev / "docs" / "mentioned.md").write_text("only mentioned\n")
    (dev / "docs" / "linked.md").write_text("linked\n")
    (dev / "docs" / "R.md").write_text("## PR-01: x\n## PR-02: y\n## PR-03: z\n"
                                       "mentioned.md in prose. [linked](./linked.md)\n")
    orphans = {f.id for f in _run(dev).findings if f.id.startswith("docs-orphan:")}
    assert orphans == {"docs-orphan:docs/lonely.md", "docs-orphan:docs/mentioned.md"}


def test_workspace_stale_state_and_git_locks(project):
    dev, _prod = project
    work = dev / ".foreman"
    work.mkdir()
    (work / "state.json").write_text(json.dumps({"prs": {"PR-01": {"status": "awaiting_approval",
                                                                   "updated": "2026-11-01T00:00:00+00:00"}}}))
    (work / "worktrees" / "PR-09").mkdir(parents=True)
    (dev / ".git" / "index.lock").write_text("")
    ids = _ids(_run(dev))
    assert {"ws:stale-state:PR-01", "ws:git-lock", "ws:orphan-worktree:PR-09"} <= ids


def test_accepted_findings(project):
    dev, prod = project
    (prod / ".env").write_text("DEPLOY_ROLE=production\nMYSTERY_FLAG=1\n")
    cfg = yaml.safe_load((dev / "foreman.yaml").read_text())
    cfg["drift"]["accepted"] = [
        {"id": "env-undocumented:MYSTERY*", "reason": "experiment"},
        {"id": "flag:dormant:PR-02", "reason": "off on purpose", "until": "2000-01-01"},  # expired
        {"id": "manual:deadbee", "reason": "gone"},
    ]
    (dev / "foreman.yaml").write_text(yaml.safe_dump(cfg))
    r = _run(dev)
    assert "env-undocumented:MYSTERY_FLAG" not in _ids(r)
    assert [a.reason for f, a in r.accepted] == ["experiment"]
    assert "flag:dormant:PR-02" in _ids(r)            # until passed: shown again
    assert "accepted:unused:manual:deadbee" in _ids(r)
    cfg["drift"]["accepted"] = [{"id": "x"}]
    (dev / "foreman.yaml").write_text(yaml.safe_dump(cfg))
    with pytest.raises(drift.DriftConfigError, match="reason"):
        _run(dev)


def test_unquoted_sha_read_as_number_is_a_config_error(project):
    dev, _prod = project
    cfg = yaml.safe_load((dev / "foreman.yaml").read_text())
    cfg["drift"]["manual_since"] = 1.234e56
    (dev / "foreman.yaml").write_text(yaml.safe_dump(cfg))
    with pytest.raises(drift.DriftConfigError, match="quote"):
        _run(dev)


def _snapshot(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_drift_is_read_only(project):
    dev, prod = project
    (prod / "app" / "main.py").write_text("print('edited')\n")  # makes the status check do real work
    before = (_snapshot(dev), _snapshot(prod))
    _run(dev)
    drift.deployment_column(load_policy(dev), Backlog.load(dev / "docs" / "roadmap.yaml"))
    assert (_snapshot(dev), _snapshot(prod)) == before


def test_missing_production_skips_production_checks(project):
    dev, _prod = project
    cfg = yaml.safe_load((dev / "foreman.yaml").read_text())
    cfg["drift"]["prod_path"] = "../nowhere"
    (dev / "foreman.yaml").write_text(yaml.safe_dump(cfg))
    r = _run(dev)
    assert "prod:unreachable" in _ids(r, "info")
    assert not any(f.area == "env" for f in r.findings)


def test_a_broken_check_does_not_hide_the_others(project):
    dev, _prod = project

    def check_boom(ctx):
        raise RuntimeError("kaputt")

    r = _run(dev, checks=(check_boom, drift.check_flags))
    assert "check-failed:boom" in _ids(r, "info")
    assert "flag:dormant:PR-02" in _ids(r)


def test_deployment_column(project):
    dev, _prod = project
    _commit(dev, "PR-03: fix\n\nForeman-PR: PR-03", {"app/fix.py": "z = 1\n"})
    policy = load_policy(dev)
    backlog = Backlog.load(policy.roadmap_yaml)
    col = drift.deployment_column(policy, backlog)
    assert col["PR-01"] == "deployed" and col["PR-02"] == "deployed"
    assert col["PR-03"] == "merged"
    assert col["PR-01b"].startswith("soak until")
    _tag(dev, "rel-2026-11-21-1")
    assert drift.deployment_column(policy, backlog)["PR-03"] == "rel-2026-11-21-1"


def test_text_report_marks_severities(project):
    dev, prod = project
    (prod / "app" / "main.py").write_text("print('edited')\n")
    text = drift.render_text(_run(dev))
    assert "🔴" in text and "→" in text and text.strip().endswith("accepted")


@pytest.mark.parametrize("path,expected", [
    ("app/x.py", True), ("scripts/a/b.sh", True), ("apps/x.py", False), ("docs/x.md", False),
])
def test_matches_paths(path, expected):
    assert drift.matches_paths(path, ("app/", "scripts/")) is expected
    assert drift.matches_paths("run_queue.sh", ("run_*.sh",))


def test_repository_config_is_valid(policy):
    cfg = drift.load_config(policy)
    assert cfg.manual_since and cfg.code_paths and "DEPLOY_ROLE" in cfg.expect_env
    assert all(a.reason for a in cfg.accepted)


def test_foreman_run_in_production_is_red(project):
    dev, prod = project
    (prod / ".foreman" / "worktrees").mkdir(parents=True)
    _git(prod, "branch", "foreman/pr-23-x")
    f = next(f for f in _run(dev).findings if f.id == "prod:foreman-run")
    assert f.severity == "red" and "foreman/pr-23-x" in f.detail


def test_cli_refuses_to_run_in_the_production_checkout(tmp_path, monkeypatch, capsys):
    from tools.foreman import cli

    assert cli.production_checkout(tmp_path) is None
    (tmp_path / ".env").write_text("APP_ENV=development\nDEPLOY_ROLE=production\n")
    assert "DEPLOY_ROLE" in cli.production_checkout(tmp_path)
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    assert cli.main(["status"]) == 2
    assert "production checkout" in capsys.readouterr().err
    (tmp_path / ".env").unlink()
    (tmp_path / ".prod").write_text("")
    assert ".prod" in cli.production_checkout(tmp_path)
