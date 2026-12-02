"""Thin git wrappers. The source of truth for "merged" is the base branch history."""

from __future__ import annotations

import re
import subprocess
from datetime import datetime
from pathlib import Path

# Commit trailers written by foreman. "Debt-*" is the legacy prefix (debt_bot era): still read, never written.
TRAILER_PREFIX = "Foreman"
LEGACY_TRAILER_PREFIXES = ("Debt",)
TRAILER = f"{TRAILER_PREFIX}-PR"
_PREFIXES = "|".join((TRAILER_PREFIX, *LEGACY_TRAILER_PREFIXES))
_TRAILER_RE = re.compile(rf"^(?:{_PREFIXES})-PR:\s*(PR-\d{{2}}[a-z]?)\s*$", re.M)


def trailer(name: str) -> str:
    """Full trailer key written by foreman, e.g. trailer("Risk") -> "Foreman-Risk"."""
    return f"{TRAILER_PREFIX}-{name}"


def pr_ids_in(message: str) -> list[str]:
    """Roadmap PR ids named by PR trailers in a commit message (current or legacy prefix)."""
    return _TRAILER_RE.findall(message)


# Any trailer that ties a commit to foreman's record: a roadmap PR, its docs commit, or a declared manual
# change ("Foreman-Manual: <reason>", written by a human, never by foreman). drift.py reports the rest.
_TRACE_RE = re.compile(rf"^(?:{_PREFIXES})-(?:PR|Docs|Manual):\s*\S", re.M)


def is_traced(message: str) -> bool:
    """True when a commit message carries a foreman trailer (PR, Docs or Manual)."""
    return bool(_TRACE_RE.search(message))


class GitError(RuntimeError):
    pass


def git(*args: str, cwd: Path, check: bool = True) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout.strip()


def rev_parse(cwd: Path, ref: str = "HEAD") -> str:
    return git("rev-parse", ref, cwd=cwd)


def current_branch(cwd: Path) -> str:
    return git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)


def is_clean(cwd: Path) -> bool:
    return git("status", "--porcelain", cwd=cwd) == ""


def branch_exists(cwd: Path, branch: str) -> bool:
    return git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", cwd=cwd, check=False) != ""


def merged_prs(cwd: Path, base: str) -> dict[str, datetime]:
    """PR ids merged into `base`, detected by 'Foreman-PR: PR-XX' (or legacy 'Debt-PR') trailers."""
    out = git("log", base, "--format=%cI%x1f%B%x1e", cwd=cwd)
    merged: dict[str, datetime] = {}
    for record in out.split("\x1e"):
        if "\x1f" not in record:
            continue
        date_s, body = record.strip().split("\x1f", 1)
        for pr_id in _TRAILER_RE.findall(body):
            when = datetime.fromisoformat(date_s)
            # keep the earliest merge time
            if pr_id not in merged or when < merged[pr_id]:
                merged[pr_id] = when
    return merged


def add_worktree(repo: Path, path: Path, branch: str, base: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return
    if branch_exists(repo, branch):
        git("worktree", "add", str(path), branch, cwd=repo)
    else:
        git("worktree", "add", "-b", branch, str(path), base, cwd=repo)


def add_detached_worktree(repo: Path, path: Path, sha: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        remove_worktree(repo, path)
    git("worktree", "add", "--detach", str(path), sha, cwd=repo)


def rebase(cwd: Path, onto: str) -> None:
    try:
        git("rebase", "-q", onto, cwd=cwd)
    except GitError:
        git("rebase", "--abort", cwd=cwd, check=False)
        raise


def remove_worktree(repo: Path, path: Path, branch: str | None = None) -> None:
    if path.exists():
        git("worktree", "remove", "--force", str(path), cwd=repo, check=False)
    git("worktree", "prune", cwd=repo, check=False)
    if branch and branch_exists(repo, branch):
        git("branch", "-D", branch, cwd=repo, check=False)


def commit_all(cwd: Path, message: str) -> bool:
    git("add", "-A", cwd=cwd)
    if git("diff", "--cached", "--name-only", cwd=cwd) == "":
        return False
    git("commit", "-q", "-m", message, cwd=cwd)
    return True


def reset_hard(cwd: Path, ref: str) -> None:
    git("reset", "-q", "--hard", ref, cwd=cwd)
    git("clean", "-q", "-fd", cwd=cwd)


def numstat(cwd: Path, base_sha: str, include_worktree: bool = True) -> str:
    """Changes vs base: committed + (optionally) staged/unstaged/untracked."""
    if include_worktree:
        git("add", "-A", "--intent-to-add", ".", cwd=cwd, check=False)
        return git("diff", "--numstat", base_sha, cwd=cwd)
    return git("diff", "--numstat", f"{base_sha}..HEAD", cwd=cwd)


def diff_text(cwd: Path, base_sha: str) -> str:
    return git("diff", f"{base_sha}..HEAD", cwd=cwd)


def squash_merge(repo: Path, branch: str, base: str, message: str) -> str:
    if current_branch(repo) != base:
        raise GitError(f"main working copy must be on '{base}' to merge")
    if not is_clean(repo):
        raise GitError("main working copy has uncommitted changes; commit or stash first")
    git("merge", "--squash", branch, cwd=repo)
    git("commit", "-q", "-m", message, cwd=repo)
    return rev_parse(repo)


def has_remote(repo: Path) -> bool:
    return git("remote", cwd=repo, check=False) != ""


def ignored_untracked(cwd: Path) -> str:
    """Untracked files hidden by .gitignore (directories collapsed)."""
    return git("ls-files", "--others", "--ignored", "--exclude-standard", "--directory", cwd=cwd, check=False)


def merged_commits(cwd: Path, base: str) -> dict[str, str]:
    """PR id -> sha of the (earliest) commit on `base` carrying its PR trailer."""
    out = git("log", base, "--reverse", "--format=%H%x1f%B%x1e", cwd=cwd)
    shas: dict[str, str] = {}
    for record in out.split("\x1e"):
        if "\x1f" not in record:
            continue
        sha, body = record.strip().split("\x1f", 1)
        for pr_id in _TRAILER_RE.findall(body):
            shas.setdefault(pr_id, sha)
    return shas


def release_tags(cwd: Path, pattern: str = "rel-*") -> list[tuple[str, str, datetime]]:
    """(tag, commit sha, tag date) for release tags, oldest first."""
    out = git("for-each-ref", f"refs/tags/{pattern}", "--sort=creatordate",
              "--format=%(refname:short)%09%(*objectname)%09%(objectname)%09%(creatordate:iso-strict)",
              cwd=cwd, check=False)
    tags = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        name, peeled, obj, date = parts
        tags.append((name, peeled or obj, datetime.fromisoformat(date)))
    return tags


def is_ancestor(cwd: Path, sha: str, of: str) -> bool:
    res = subprocess.run(["git", "merge-base", "--is-ancestor", sha, of], cwd=cwd, capture_output=True)
    return res.returncode == 0


def released_prs(cwd: Path, base: str, pattern: str = "rel-*") -> dict[str, datetime]:
    """PR id -> date of the earliest release tag that contains its merge commit."""
    tags = release_tags(cwd, pattern)
    out: dict[str, datetime] = {}
    if not tags:
        return out
    for pr_id, sha in merged_commits(cwd, base).items():
        for _name, tag_sha, when in tags:
            if is_ancestor(cwd, sha, tag_sha):
                out[pr_id] = when
                break
    return out
