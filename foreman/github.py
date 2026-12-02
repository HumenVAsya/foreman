"""GitHub integration through the `gh` CLI (optional; GitHub mode only)."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


class GitHubError(RuntimeError):
    pass


def _gh(*args: str, cwd: Path) -> str:
    res = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0:
        raise GitHubError(f"gh {' '.join(args)}: {res.stderr.strip()}")
    return res.stdout.strip()


def available(cwd: Path) -> bool:
    if not shutil.which("gh"):
        return False
    return subprocess.run(["gh", "auth", "status"], cwd=cwd, capture_output=True).returncode == 0


def ensure_labels(cwd: Path, names: list[str]) -> None:
    colors = {"risk:green": "2ea44f", "risk:yellow": "dbab09", "risk:red": "d73a4a", "hold": "6f42c1"}
    for name in names:
        subprocess.run(
            ["gh", "label", "create", name, "--force", "--color", colors.get(name, "ededed")],
            cwd=cwd, capture_output=True,
        )


def push(cwd: Path, branch: str) -> None:
    res = subprocess.run(["git", "push", "-u", "origin", branch, "--force-with-lease"],
                         cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0:
        raise GitHubError(f"git push failed: {res.stderr.strip()}")


def open_pr(cwd: Path, base: str, branch: str, title: str, body: str, labels: list[str]) -> str:
    ensure_labels(cwd, labels)
    args = ["pr", "create", "--base", base, "--head", branch, "--title", title, "--body", body]
    for label in labels:
        args += ["--label", label]
    return _gh(*args, cwd=cwd)


def enable_automerge(cwd: Path, pr_url: str) -> None:
    _gh("pr", "merge", pr_url, "--auto", "--squash", cwd=cwd)


def sweep_yellow(cwd: Path, window_hours: int, hold_label: str, dry_run: bool = False) -> list[str]:
    """Merge risk:yellow PRs older than the window, with green checks and no hold label."""
    raw = _gh("pr", "list", "--label", "risk:yellow", "--state", "open",
              "--json", "url,createdAt,labels,statusCheckRollup,title", cwd=cwd)
    merged = []
    now = datetime.now(timezone.utc)
    for pr in json.loads(raw or "[]"):
        labels = {lbl["name"] for lbl in pr.get("labels", [])}
        if hold_label in labels:
            continue
        created = datetime.fromisoformat(pr["createdAt"].replace("Z", "+00:00"))
        if now - created < timedelta(hours=window_hours):
            continue
        checks = pr.get("statusCheckRollup") or []
        if not checks or any((c.get("conclusion") or c.get("state")) not in ("SUCCESS", "NEUTRAL", "SKIPPED") for c in checks):
            continue
        if not dry_run:
            _gh("pr", "merge", pr["url"], "--squash", cwd=cwd)
        merged.append(pr["url"])
    return merged
