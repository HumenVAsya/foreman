"""Diff analysis against policy path patterns."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fnmatch import fnmatch

from tools.foreman.config import Policy


@dataclass(frozen=True)
class FileChange:
    path: str
    added: int
    deleted: int


@dataclass
class DiffReport:
    files: list[FileChange] = field(default_factory=list)
    sensitive: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    human: list[str] = field(default_factory=list)
    golden: list[str] = field(default_factory=list)  # golden expectations modified/deleted (not just added)
    tests_changed: bool = False
    weighted_lines: float = 0.0  # lines with tests/scripts discounted (see policy risk.size_discount)

    @property
    def changed_lines(self) -> int:
        return sum(f.added + f.deleted for f in self.files)

    @property
    def is_empty(self) -> bool:
        return not self.files


def _match(path: str, patterns: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1]
    for pat in patterns:
        if fnmatch(path, pat) or ("/" not in pat and fnmatch(name, pat)):
            return True
        # "dir/*" should also match nested files ("dir/a/b.py")
        if pat.endswith("/*") and path.startswith(pat[:-1]):
            return True
    return False


def parse_numstat(text: str) -> list[FileChange]:
    files = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, deleted, path = parts
        # binary files show "-" for counts
        a = int(added) if added.isdigit() else 0
        d = int(deleted) if deleted.isdigit() else 0
        if " => " in path:  # rename: "dir/{old => new}.py" or "old => new"
            m = re.match(r"^(.*)\{.* => (.*)\}(.*)$", path)
            path = f"{m.group(1)}{m.group(2)}{m.group(3)}" if m else path.split(" => ")[-1]
            path = path.replace("//", "/")
        files.append(FileChange(path=path, added=a, deleted=d))
    return files


def analyze(files: list[FileChange], policy: Policy) -> DiffReport:
    rep = DiffReport(files=files)
    disc = policy.risk.get("size_discount", {}) or {}
    factor = float(disc.get("factor", 1.0))
    disc_paths = tuple(disc.get("paths", []))
    for f in files:
        lines = f.added + f.deleted
        rep.weighted_lines += lines * factor if _match(f.path, disc_paths) else lines
        living = tuple((policy.docs or {}).get("living", []) or ())
        if _match(f.path, policy.forbidden_paths) and not (living and _match(f.path, living)):
            rep.forbidden.append(f.path)  # living docs (e.g. .env.sample) are exempt: see docs_rules.py
        if _match(f.path, policy.sensitive_paths):
            rep.sensitive.append(f.path)
        if _match(f.path, policy.human_paths):
            rep.human.append(f.path)
        # an existing expectation was rewritten if lines were deleted; brand-new goldens (PR-17) are fine
        if f.deleted and _match(f.path, policy.golden_paths):
            rep.golden.append(f.path)
        if _match(f.path, policy.test_paths):
            rep.tests_changed = True
    return rep
