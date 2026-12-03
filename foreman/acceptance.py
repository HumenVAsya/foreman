"""Acceptance criteria in a PR spec, and whether the PR's tests prove them (F-12).

A spec may carry an **Acceptance** block: one bullet per behaviour, each naming the test that proves it:

    **Acceptance**
    - Given an -SS landing whose form was replaced by a gooffer link, when the AI editor validates it, then nothing
      is rolled back → `tests/test_ai_landing_editor.py::test_ss_landing_without_form_is_valid`
    - Given a rollback, then result.json has the warning ai_editor_rolled_back
      → `tests/test_scraper.py::test_rollback_warns`

A criterion is **proven** when every test it names exists in the PR and fails on the base commit (F-10 runs the PR's
changed test modules there). Prose stays prose; the named tests make it executable.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

# the block runs until the next bold label (**Verification**, **Not in this PR:** …), a heading or the end
_BLOCK_RE = re.compile(r"\*\*Acceptance[^*\n]*\*\*(.*?)(?=\n\s*(?:- )?\*\*[A-Z][^*\n]*\*\*|\n#{1,6} |\Z)", re.S)
_REF_RE = re.compile(r"`([\w./-]+\.py)::([\w:\[\].,=-]+)`")
_BULLET_RE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*)$")

PROVEN, NOT_PROVEN, MISSING, UNTESTED = "proven", "not_proven", "missing", "untested"


@dataclass
class Criterion:
    index: int
    text: str
    tests: list[tuple[str, str]] = field(default_factory=list)  # (path, test name incl. class)


@dataclass
class Coverage:
    index: int
    text: str
    status: str
    detail: str = ""


def blocks(spec: str) -> list[str]:
    """The raw Acceptance block(s) of a spec, normalised (for the spec-refresh guard)."""
    return [re.sub(r"\s+", " ", m.group(0)).strip() for m in _BLOCK_RE.finditer(spec or "")]


def parse(spec: str) -> list[Criterion]:
    out: list[Criterion] = []
    for m in _BLOCK_RE.finditer(spec or ""):
        current: list[str] | None = None
        items: list[list[str]] = []
        for line in m.group(1).splitlines():
            b = _BULLET_RE.match(line)
            if b:
                current = [b.group(1).strip()]
                items.append(current)
            elif current is not None and line.strip():
                current.append(line.strip())
        for lines in items:
            text = " ".join(lines)
            refs = [(p, n) for p, n in _REF_RE.findall(text)]
            out.append(Criterion(len(out) + 1, text, refs))
    return out


def _module(test_id: str) -> str:
    return test_id.split("::", 1)[0].split(".", 1)[0]


def _last(name: str) -> str:
    return re.sub(r"\[.*\]$", "", name.split("::")[-1])


def _defined(path: Path, name: str) -> bool:
    if not path.is_file():
        return False
    return re.search(rf"^\s*(?:async\s+)?def\s+{re.escape(_last(name))}\s*\(", path.read_text(
        encoding="utf-8", errors="replace"), re.M) is not None


def coverage(criteria: list[Criterion], wt: Path, proof) -> list[Coverage]:
    """Per criterion: proven / not_proven / missing / untested, from the worktree and the F-10 result on base."""
    failing = list(getattr(proof, "failing", []) or [])
    ran = set(getattr(proof, "modules", []) or [])
    import_error = getattr(proof, "status", "") == "proves" and not failing  # the modules could not run on base
    # a module that cannot even be imported on base is reported by pytest as ONE failing case named after the
    # module ("test_x", no "::"): every test in it depends on the change (2026-12-03, PR-44: 0 of 10 "proven")
    module_failed = {_module(f) for f in failing if "::" not in f or _last(f) == _module(f)}
    out: list[Coverage] = []
    for c in criteria:
        if not c.tests:
            out.append(Coverage(c.index, c.text, UNTESTED, "names no test (`path.py::test_name`)"))
            continue
        problems: list[str] = []
        status = PROVEN
        for path, name in c.tests:
            if not _defined(wt / path, name):
                problems.append(f"`{path}::{name}` does not exist in the PR")
                status = MISSING
                continue
            if path not in ran:
                problems.append(f"`{path}::{name}` was not changed by the PR, so it passed on base already")
                status = status if status == MISSING else NOT_PROVEN
                continue
            stem = Path(path).stem
            if import_error or stem in module_failed or any(
                    _module(f) == stem and _last(f) == _last(name) for f in failing):
                continue
            problems.append(f"`{path}::{name}` passes on base without the change")
            status = status if status == MISSING else NOT_PROVEN
        out.append(Coverage(c.index, c.text, status, "; ".join(problems) or "every named test fails on base"))
    return out


def summary(cov: list[Coverage]) -> str:
    proven = sum(1 for c in cov if c.status == PROVEN)
    return f"acceptance: {proven} of {len(cov)} criteria proven by a test that fails on base"


def as_dicts(cov: list[Coverage]) -> list[dict]:
    return [asdict(c) for c in cov]
