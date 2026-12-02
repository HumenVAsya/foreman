"""Mechanical checks that the implementer did not weaken the test suite.

The prompt already forbids it; this makes it visible regardless of what the model says. Findings do not fail
the gates (some roadmap PRs legitimately remove a stale test), they force a human decision (red) instead.
"""

from __future__ import annotations

import re
from collections import Counter

from tools.foreman.diffstat import _match

_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(")
_SKIP = re.compile(r"pytest\.mark\.(skip|skipif|xfail)\b|pytest\.(skip|xfail)\(|unittest\.skip|@skip\b|"
                   r"pytest\.importorskip\(")
_ASSERT = re.compile(r"^\s*assert\b|\.assert_\w+\(|pytest\.raises\(|self\.assert\w+\(")
_NOQA_COLLECT = re.compile(r"__test__\s*=\s*False|collect_ignore")


def _files(diff: str):
    """Yield (path, removed lines, added lines) per file of a unified diff."""
    path, removed, added = None, [], []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            if path is not None:
                yield path, removed, added
            m = re.match(r"diff --git a/(.*?) b/(.*)$", line)
            path, removed, added = (m.group(2) if m else None), [], []
        elif line.startswith(("+++", "---")):
            continue
        elif line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    if path is not None:
        yield path, removed, added


def scan_test_diff(diff: str, test_paths: tuple[str, ...]) -> list[str]:
    findings: list[str] = []
    for path, removed, added in _files(diff):
        if not path or not _match(path, test_paths) and not path.endswith("conftest.py"):
            continue
        gone = Counter(m.group(1) for l in removed if (m := _TEST_DEF.match(l)))
        gone.subtract(Counter(m.group(1) for l in added if (m := _TEST_DEF.match(l))))
        names = sorted(n for n, c in gone.items() if c > 0)
        if names:
            findings.append(f"{path}: test function(s) removed: {', '.join(names[:10])}")
        skips = sum(1 for l in added if _SKIP.search(l)) - sum(1 for l in removed if _SKIP.search(l))
        if skips > 0:
            findings.append(f"{path}: {skips} skip/xfail marker(s) added")
        asserts = sum(1 for l in removed if _ASSERT.search(l)) - sum(1 for l in added if _ASSERT.search(l))
        if asserts > 0:
            findings.append(f"{path}: {asserts} more assertion(s) removed than added")
        if any(_NOQA_COLLECT.search(l) for l in added):
            findings.append(f"{path}: test collection disabled (__test__ = False / collect_ignore)")
    return findings


# ----------------------------------------------------------------- secrets
_SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("OpenAI/Anthropic key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("credential assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d|auth|bearer)\w*['\"]?\s*(?:=>|[:=])\s*['\"]"
        r"(?!\s*['\"])(?![^'\"]*(?:REDACTED|example|changeme|placeholder|dummy|xxx|test|fake|\*\*\*))"
        r"[^'\"\s]{12,}['\"]")),
]
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_EMAIL_OK = re.compile(r"(?i)@(?:example\.(?:com|org|net)|test\.|localhost|users\.noreply\.github\.com|anthropic\.com)|noreply@")


def scan_secrets(diff: str, data_paths: tuple[str, ...] = ()) -> list[str]:
    """Secrets in ADDED lines anywhere; real-looking e-mails only in data/fixture paths."""
    findings: list[str] = []
    for path, _removed, added in _files(diff):
        if not path:
            continue
        hits: dict[str, int] = {}
        for line in added:
            for name, rx in _SECRET_PATTERNS:
                if rx.search(line):
                    hits[name] = hits.get(name, 0) + 1
            if data_paths and _match(path, data_paths):
                if any(not _EMAIL_OK.search(m.group(0)) for m in _EMAIL.finditer(line)):
                    hits["e-mail address"] = hits.get("e-mail address", 0) + 1
        findings += [f"{path}: {n} x {name}" for name, n in sorted(hits.items())]
    return findings


# ----------------------------------------------------------------- ignored files
_CACHE_DIRS = (".venv/", "venv/", "__pycache__/", ".pytest_cache/", ".ruff_cache/", ".mypy_cache/",
               "node_modules/", ".tmp_tests/", ".DS_Store")


def ignored_new_files(listing: str) -> list[str]:
    """From `git ls-files --others --ignored --exclude-standard --directory`: files a commit will silently miss.

    Caches and virtualenvs are expected; anything else under the worktree (fixtures, data, source) means the
    tests may pass locally but fail on a clean checkout.
    """
    out = []
    for line in listing.splitlines():
        p = line.strip()
        if not p or any(c in p for c in _CACHE_DIRS) or p.endswith((".pyc", ".pyo", ".log")) or ".egg-info" in p:
            continue
        out.append(p)
    return sorted(out)


def golden_regenerated(log_paths) -> list[str]:
    """F-09: the implementer ran a golden regeneration command (seen in its own log). Not a failing check: it makes
    the PR red, so the owner looks at the rewritten expectations."""
    found = []
    for path in log_paths:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "--update-golden" in text:
            found.append(f"the implementer ran --update-golden ({path.name}): expectations may have been "
                         f"regenerated to match the new output")
    return found
