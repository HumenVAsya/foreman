"""Living documentation that the implementer keeps current in the same PR, and the rules that enforce it.

Configured in foreman.yaml:

    docs:
      living: [docs/ARCHITECTURE.md, .env.sample]   # the implementer may (and should) edit these,
                                                    # even if a forbidden pattern such as `.env.*` matches
      rules:
        - name: new-config-field
          paths: [app/core/config.py]
          added_line: '^\\s+[a-z_]+\\s*:'           # rule fires when an added line matches ...
          require: [.env.sample]                    # ... and none of these files changed
          message: New settings need a line in .env.sample.
        - name: new-module
          paths: ["app/*"]
          new_files: true                           # rule fires for added files only
          exclude: ["*/__init__.py"]
          require: [docs/ARCHITECTURE.md]

A violated rule is a failing check: it is fed back to the implementer like a failing test, so the agent fixes
the docs in the loop. A roadmap PR can opt out of a rule with `docs_exempt: [rule-name]` in roadmap.yaml.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tools.foreman.config import Policy
from tools.foreman.diffstat import _match


@dataclass(frozen=True)
class DocsRule:
    name: str
    paths: tuple[str, ...]
    require: tuple[str, ...]
    message: str = ""
    added_line: str | None = None
    new_files: bool = False
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class Violation:
    rule: DocsRule
    files: tuple[str, ...]

    def text(self) -> str:
        need = " or ".join(f"`{r}`" for r in self.rule.require)
        why = f" {self.rule.message}" if self.rule.message else ""
        return f"[{self.rule.name}] {', '.join(self.files[:5])} changed, but {need} did not.{why}"


def living(policy: Policy) -> tuple[str, ...]:
    return tuple((policy.docs or {}).get("living", []) or ())


def rules(policy: Policy) -> list[DocsRule]:
    out = []
    for raw in (policy.docs or {}).get("rules", []) or []:
        out.append(DocsRule(
            name=str(raw["name"]),
            paths=tuple(raw.get("paths", [])),
            require=tuple(raw.get("require", [])),
            message=str(raw.get("message", "")),
            added_line=raw.get("added_line"),
            new_files=bool(raw.get("new_files", False)),
            exclude=tuple(raw.get("exclude", [])),
        ))
    return out


def added_lines_by_file(diff: str) -> dict[str, list[str]]:
    """Added lines per file from a unified diff (files with only deletions map to [])."""
    out: dict[str, list[str]] = {}
    current = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*?) b/(.*)", line)
            current = m.group(2) if m else None
            if current:
                out.setdefault(current, [])
        elif line.startswith("+++ ") or line.startswith("--- "):
            continue
        elif current and line.startswith("+"):
            out[current].append(line[1:])
    return out


def new_files(name_status: str) -> set[str]:
    """Paths with status A in `git diff --name-status` output."""
    out = set()
    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].startswith("A"):
            out.add(parts[-1])
    return out


def check(policy: Policy, diff: str, name_status: str, exempt: tuple[str, ...] = ()) -> list[Violation]:
    changed = added_lines_by_file(diff)
    added = new_files(name_status)
    changed_paths = set(changed) | added
    found = []
    for rule in rules(policy):
        if rule.name in exempt:
            continue
        pattern = re.compile(rule.added_line) if rule.added_line else None
        hits = []
        for path in sorted(changed_paths):
            if not _match(path, rule.paths) or (rule.exclude and _match(path, rule.exclude)):
                continue
            if rule.new_files and path not in added:
                continue
            if pattern is not None and not any(pattern.search(line) for line in changed.get(path, [])):
                continue
            hits.append(path)
        if hits and not any(_match(p, rule.require) for p in changed_paths):
            found.append(Violation(rule, tuple(hits)))
    return found


def prompt_section(policy: Policy) -> str:
    docs = living(policy)
    if not docs:
        return ""
    lines = [
        "## Documentation (part of the change)",
        "Keep these files true in the SAME PR. Edit only the parts your change makes outdated; do not rewrite them:",
        *[f"- `{d}`" for d in docs],
        "Update them when you add a module or file, add or change a configuration/environment variable "
        "(add it to the sample env file with its default and a one-line comment), change a public function, "
        "an output file or a ticket/state transition, or change how to run something.",
    ]
    rs = rules(policy)
    if rs:
        lines.append("These rules are checked mechanically after you finish (a violation counts as a failing check):")
        lines += [f"- {r.name}: changes in {', '.join(r.paths)} require a change in {' or '.join(r.require)}"
                  + (f" ({r.message})" if r.message else "") for r in rs]
    return "\n".join(lines)
