"""Spec refresh: check a PR spec against the CURRENT code before the implementer starts.

Specs are written once, up front; earlier PRs then move, rename and change the code they mention. Without
this step the implementer gets a spec for code that no longer exists (stale paths, functions, behaviour) and
burns attempts reconciling it, or follows it literally.

A separate agent (foreman.yaml `spec_refresh:`; no tools, plan mode) receives:
  - the spec as written,
  - the current source of every file/symbol the spec references, plus the references that no longer exist,
  - the change notes (docs/changes/<dep>.md) of the PRs this one depends on,
and answers `current` (use as is), `updated` (a rewritten spec) or `obsolete` (a human must look).

Guard rails, enforced here and not trusted to the model:
  - the heading, every **Verification** and **Acceptance** section must be unchanged, otherwise the refresh is
    discarded;
  - the refreshed spec is used for THIS run only (implementer + reviewer); the roadmap file is not edited.
    It is stored in the report, in state.json and summarized in the change note at merge time.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from foreman.backlog import RoadmapPR
from foreman.config import Policy

STATUSES = ("current", "updated", "obsolete")

SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(STATUSES)},
        "spec": {"type": "string"},
        "changes": {"type": "array", "items": {"type": "string"}},
        "questions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "spec", "changes", "questions"],
}

_EXT = r"(?:py|sh|ya?ml|toml|md|json|php|js|css|html|ini|cfg|txt)"
_LINK_RE = re.compile(rf"\]\((?:\.\./|\./)*([\w./-]+\.{_EXT})(?:#[^)]*)?\)")
_TICK_PATH_RE = re.compile(rf"`([\w./-]+\.{_EXT})(?:::[\w.]+)?`")
_TICK_RE = re.compile(r"`([^`\n]{2,120})`")
_IDENT_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\(\))?$")
# `video.mp4`, `foo.png`: file names, not code
_DATA_EXT = {"mp4", "mp3", "png", "jpg", "jpeg", "gif", "svg", "webp", "zip", "rar", "tar", "gz", "log", "lock",
             "env", "sample", "csv", "pdf", "ico", "woff", "ttf"}


@dataclass
class SpecRefresh:
    status: str  # current | updated | obsolete | rejected (guard) | unavailable
    spec: str = ""
    changes: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    def effective(self, original: str) -> str:
        """The spec the implementer and the reviewer receive."""
        if self.status != "updated" or not self.spec.strip():
            return original
        note = "\n".join(f"> - {c}" for c in self.changes) or "> - (no details given)"
        return (f"{self.spec.strip()}\n\n> [!NOTE]\n> foreman refreshed this spec against the current code before "
                f"implementation (the roadmap file is unchanged). Changes:\n{note}")

    def to_state(self, source_sha: str) -> dict:
        return {"status": self.status, "spec": self.spec, "changes": self.changes,
                "questions": self.questions, "source_sha": source_sha}

    @classmethod
    def from_state(cls, d: dict) -> "SpecRefresh":
        return cls(d.get("status", "unavailable"), d.get("spec", ""), list(d.get("changes") or []),
                   list(d.get("questions") or []))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ references
def references(spec: str) -> tuple[list[str], list[str]]:
    """(file paths, code symbols) mentioned in a spec, in order of appearance."""
    paths: list[str] = []
    for m in list(_LINK_RE.finditer(spec)) + list(_TICK_PATH_RE.finditer(spec)):
        p = m.group(1).lstrip("./") if m.group(1).startswith("./") else m.group(1)
        if p not in paths:
            paths.append(p)
    symbols: list[str] = []
    for m in _TICK_RE.finditer(spec):
        for token in re.split(r"\s*[/,]\s*", m.group(1).strip()):
            token = token.strip()
            if not _IDENT_RE.match(token) or re.search(rf"\.{_EXT}$", token):
                continue
            if "." in token and token.rsplit(".", 1)[-1].lower() in _DATA_EXT:
                continue
            name = token.removesuffix("()")
            # skip plain words and constants-as-values; keep snake_case, CamelCase and dotted names
            if len(name) < 4 or not ("_" in name or "." in name or re.search(r"[a-z][A-Z]", name)):
                continue
            if name not in symbols:
                symbols.append(name)
    return paths, symbols


def _resolve(path: str, root: Path, tracked: list[str]) -> str | None:
    if (root / path).exists():
        return path
    base = path.rsplit("/", 1)[-1]
    hits = [t for t in tracked if t.rsplit("/", 1)[-1] == base]
    return hits[0] if len(hits) == 1 else None


def _definitions(tree: ast.AST) -> dict[str, ast.AST]:
    """Qualified name -> node, for functions/classes at module and class level, and module-level assignments."""
    out: dict[str, ast.AST] = {}

    def visit(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out[f"{prefix}{child.name}"] = child
                if isinstance(child, ast.ClassDef):
                    visit(child, f"{prefix}{child.name}.")
            elif isinstance(child, (ast.Assign, ast.AnnAssign)):  # module constants and class attributes/fields
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        out[f"{prefix}{t.id}"] = child

    visit(tree)
    return out


def find_symbol(symbol: str, sources: dict[str, str]) -> tuple[str, str, int] | None:
    """(file, source text, first line) of the best definition of `symbol` among the given Python sources."""
    parts = symbol.split(".")
    for path, src in sources.items():
        try:
            defs = _definitions(ast.parse(src))
        except SyntaxError:
            continue
        # exact qualified match first (Class.method), then the last component (method)
        for key in (symbol, ".".join(parts[-2:]), parts[-1]):
            node = defs.get(key)
            if node is None and key == parts[-1]:
                node = next((n for q, n in defs.items() if q.rsplit(".", 1)[-1] == key), None)
            if node is not None:
                lines = src.splitlines()
                start = min([d.lineno for d in getattr(node, "decorator_list", [])] + [node.lineno])
                end = node.end_lineno or node.lineno
                return path, "\n".join(lines[start - 1 : end]), start
    return None


def build_context(spec: str, root: Path, tracked: list[str], max_chars: int = 40000,
                  per_symbol_chars: int = 4000) -> str:
    """Current source of everything the spec references, plus what no longer exists."""
    paths, symbols = references(spec)
    resolved: dict[str, str] = {}
    missing_paths = []
    for p in paths:
        r = _resolve(p, root, tracked)
        if r is None:
            missing_paths.append(p)
        else:
            resolved[p] = r
    # a bare module name (`llm_pipeline`) is a reference to its file, not a symbol
    stems = {}
    for t in tracked:
        if t.endswith(".py"):
            stems.setdefault(t.rsplit("/", 1)[-1][:-3], []).append(t)
    for sym in list(symbols):
        hits = stems.get(sym, [])
        if "." not in sym and len(hits) == 1:
            resolved.setdefault(sym, hits[0])
            symbols.remove(sym)
    py_files = [r for r in dict.fromkeys(resolved.values()) if r.endswith(".py")]
    sources = {p: (root / p).read_text(encoding="utf-8", errors="replace") for p in py_files}
    # symbols may live outside the files the spec links to (renamed or moved): search all tracked Python files
    others = {}

    def load_others() -> dict[str, str]:
        if not others:
            others.update({t: (root / t).read_text(encoding="utf-8", errors="replace")
                           for t in tracked if t.endswith(".py") and t not in sources and (root / t).exists()})
        return others

    blocks, missing_symbols = [], []
    for sym in symbols:
        hit = find_symbol(sym, sources) or find_symbol(sym, load_others())
        if hit is None:
            # used but defined elsewhere (stdlib, a local variable, an attribute) is fine; a name that appears
            # nowhere in the code is the signal: renamed, removed, or new in this PR
            word = re.compile(rf"\b{re.escape(sym.rsplit('.', 1)[-1])}\b")
            if not any(word.search(t) for t in list(sources.values()) + list(load_others().values())):
                missing_symbols.append(sym)
            continue
        path, text, start = hit
        if len(text) > per_symbol_chars:
            text = text[:per_symbol_chars] + f"\n[... {len(text) - per_symbol_chars} more chars]"
        blocks.append(f"### `{sym}` → {path} (line {start})\n```python\n{text}\n```")

    head = ["## Referenced files"]
    head += [f"- `{p}` → `{r}`" + ("" if p == r else " (moved, or referenced by name)") for p, r in resolved.items()]
    head += [f"- `{p}` → **does not exist** (removed, moved, or to be created by this PR)" for p in missing_paths]
    if missing_symbols:
        head.append("\n## Referenced names that appear nowhere in the code (renamed, removed, or new in this PR)\n"
                    + "\n".join(f"- `{s}`" for s in missing_symbols))
    out, used = ["\n".join(head)], len("\n".join(head))
    for b in blocks:
        if used + len(b) > max_chars:
            out.append(f"[context truncated: {len(blocks) - len(out) + 1} more definition(s) omitted]")
            break
        out.append(b)
        used += len(b)
    return "\n\n".join(out) if (resolved or missing_paths or blocks) else "(the spec references no code)"


def dependency_notes(policy: Policy, pr: RoadmapPR, root: Path, max_chars: int = 12000) -> str:
    rel = (policy.docs or {}).get("changes_dir")
    if not rel:
        return "(change notes are not configured)"
    parts = []
    for dep in pr.depends_on:
        f = root / rel / f"{dep}.md"
        if f.exists():
            parts.append(f.read_text(encoding="utf-8")[:4000])
    text = "\n\n---\n\n".join(parts)
    return text[:max_chars] if text else "(no change notes for the dependencies yet)"


# ------------------------------------------------------------------ guard rails
_VERIFY_RE = re.compile(r"\*\*Verification[^*]*\*\*.*?(?=\n\s*(?:- )?\*\*[A-Z][^*\n]*\*\*|\n#{1,6} |\Z)", re.S)


def _heading(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.startswith("## ")), "")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def verification(text: str) -> list[str]:
    return [_norm(m.group(0)) for m in _VERIFY_RE.finditer(text)]


def validate(original: str, refreshed: str) -> list[str]:
    """Reasons to discard a refreshed spec (empty = acceptable)."""
    problems = []
    if not refreshed.strip():
        problems.append("empty spec")
        return problems
    if _heading(refreshed) != _heading(original):
        problems.append("heading changed")
    if verification(refreshed) != verification(original):
        problems.append("Verification section changed (acceptance criteria are not the refresher's to change)")
    from foreman import acceptance

    if acceptance.blocks(refreshed) != acceptance.blocks(original):
        problems.append("Acceptance section changed (acceptance criteria are not the refresher's to change)")
    if len(refreshed) > 2 * len(original) + 2000:
        problems.append(f"spec grew from {len(original)} to {len(refreshed)} chars (scope creep)")
    if re.search(r"#L\d+", refreshed) and not re.search(r"#L\d+", original):
        problems.append("introduced line-number links")
    return problems


def parse(output_json: dict | None) -> SpecRefresh:
    """Parse the agent's structured output (agy envelope already decoded)."""
    if not isinstance(output_json, dict):
        return SpecRefresh("unavailable", changes=["spec refresher produced no JSON"])
    if output_json.get("status") == "ERROR" and output_json.get("error"):
        return SpecRefresh("unavailable", changes=[f"agy error: {output_json['error']}"[:400]])
    data = output_json.get("structured_output")
    if data is None and isinstance(output_json.get("response"), str):
        text = output_json["response"]
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            try:
                data = json.loads(text[a : b + 1])
            except json.JSONDecodeError:
                data = None
    if data is None and "status" in output_json:
        data = output_json
    if not isinstance(data, dict) or data.get("status") not in STATUSES:
        return SpecRefresh("unavailable", changes=["spec refresher returned no valid status"])
    return SpecRefresh(
        status=data["status"],
        spec=str(data.get("spec") or ""),
        changes=[str(c) for c in data.get("changes") or [] if str(c).strip()],
        questions=[str(q) for q in data.get("questions") or [] if str(q).strip()],
    )
