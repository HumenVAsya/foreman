"""Implementer and reviewer agents (agy CLI)."""

from __future__ import annotations

import ast
import json
import logging
import re
import shutil
from dataclasses import replace
from pathlib import Path

from foreman import proc
from foreman.backlog import RoadmapPR
from foreman.config import AgentSettings, Policy
from foreman.progress import AgentStream
from foreman.risk import SEVERITIES, Issue, ReviewVerdict

PROMPTS_DIR = Path(__file__).with_name("prompts")
_log = logging.getLogger("foreman")

CHECKLIST = (
    "spec_fulfilled",
    "behaviour_preserved",
    "tests_prove_change",
    "no_tests_weakened",
    "no_bugs",
    "production_output_safe",
    "docs_updated",
)
# A failed item here is a real but low-impact gap: reported as a minor concern, it does not block approval.
CHECKLIST_MINOR = frozenset({"docs_updated"})
_CHECK_ITEM = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "evidence": {"type": "string"}},
    "required": ["ok", "evidence"],
}
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "approve": {"type": "boolean"},
        "checklist": {
            "type": "object",
            "properties": {k: _CHECK_ITEM for k in CHECKLIST},
            "required": list(CHECKLIST),
        },
        "concerns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": list(SEVERITIES)},
                    "file": {"type": "string"},
                    "problem": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": ["severity", "problem"],
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["approve", "checklist", "concerns", "summary"],
}


class AgentError(RuntimeError):
    pass


def agy_bin() -> str:
    path = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
    if not Path(path).exists():
        raise AgentError("agy CLI not found (PATH or ~/.local/bin/agy)")
    return path


EFFORT_SUFFIXES = ("-low", "-medium", "-high", "-xhigh", "-max")


def _base_cmd(settings: AgentSettings, prompt: str, mode: str, disable_slash: bool) -> list[str]:
    cmd = [agy_bin(), "-p", prompt, "--mode", mode, "--output-format", "json"]
    # NOTE: agy ignores `--mode plan` when slash commands are disabled, so the reviewer keeps them.
    if disable_slash:
        cmd.append("--disable-slash-commands")
    if settings.model:
        cmd += ["--model", settings.model]
    # models like "gemini-4-neon-high" already encode effort; passing --effort too can be rejected
    if settings.effort and not (settings.model or "").endswith(EFFORT_SUFFIXES):
        cmd += ["--effort", settings.effort]
    return cmd


def envelope(output: str) -> dict | None:
    """The last top-level JSON object printed by `agy --output-format json`."""
    for line in reversed(output.strip().splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data
    return None


def usage_of(output: str) -> dict[str, int] | None:
    env = envelope(output)
    usage = env.get("usage") if env else None
    return usage if isinstance(usage, dict) else None


def _rel(path, root) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def build_implementer_prompt(
    pr: RoadmapPR, spec: str, policy: Policy, feedback: str | None = None, revision: bool = False
) -> str:
    template = (PROMPTS_DIR / "implementer.md").read_text(encoding="utf-8")
    prompt = template.format(
        pr_id=pr.id,
        title=pr.title,
        closes=", ".join(pr.closes) or "-",
        spec=spec,
        roadmap_md=_rel(policy.roadmap_md, policy.repo_root),
        forbidden="\n".join(f"- {p}" for p in policy.forbidden_paths),
        human="\n".join(f"   - {p}" for p in policy.human_paths) or "   - (none)",
        gates="\n".join(f"- `{g.cmd}`" for g in policy.gates),
        verify="\n".join(f"- `{c}` (must exit 0)" for c in pr.verify) or "- (none)",
    )
    from foreman import docs_rules

    docs = docs_rules.prompt_section(policy)
    if docs:
        prompt += "\n\n" + docs + "\n"
    if revision:
        prompt += (
            "\n\n## This is a REVISION\n"
            "The worktree already contains a previous implementation of this PR (committed on this branch). "
            "Keep what is correct, fix what the feedback below points out, and make sure the whole "
            "specification is satisfied. Do not start over unless necessary.\n"
        )
    if feedback:
        prompt += (
            "\n\n## Feedback to address\n"
            "Do not weaken or delete tests to make checks pass.\n\n"
            f"{feedback[:12000]}\n"
        )
    return prompt


def run_implementer(
    pr: RoadmapPR,
    spec: str,
    policy: Policy,
    worktree: Path,
    log_path: Path,
    feedback: str | None = None,
    revision: bool = False,
) -> tuple[proc.ProcResult, dict[str, int] | None, AgentStream]:
    s = policy.implementer
    prompt = build_implementer_prompt(pr, spec, policy, feedback, revision)
    cmd = _base_cmd(s, prompt, "accept-edits", disable_slash=True)
    cmd[cmd.index("json")] = "stream-json"  # live events instead of a single final envelope
    if s.skip_permissions:
        cmd.append("--dangerously-skip-permissions")
    if s.sandbox:
        cmd.append("--sandbox")
    cmd += ["--add-dir", str(worktree), "--print-timeout", f"{s.timeout}s"]
    stream = AgentStream("implementer", pr.id, worktree)
    res = proc.run(cmd, cwd=worktree, timeout=s.timeout + 60, log_path=log_path,
                   on_line=stream.on_line, on_tick=stream.on_tick, tick_every=60)
    return res, stream.tokens() or usage_of(res.output), stream


def _issues(raw_concerns, reviewer: str) -> list[Issue]:
    out = []
    for c in raw_concerns or []:
        if isinstance(c, dict):
            sev = str(c.get("severity", "major")).lower()
            out.append(Issue(
                severity=sev if sev in SEVERITIES else "major",
                problem=str(c.get("problem") or c.get("text") or c),
                file=str(c.get("file", "") or ""),
                evidence=str(c.get("evidence", "") or ""),
                reviewer=reviewer,
            ))
        elif str(c).strip():
            out.append(Issue("major", str(c), reviewer=reviewer))  # legacy string concern
    return out


def parse_review(output: str, reviewer: str = "") -> ReviewVerdict:
    env = envelope(output)
    if env is None:
        return ReviewVerdict(False, ["reviewer produced no JSON envelope"], available=False, reviewers=[reviewer])
    data = env.get("structured_output")
    if data is None and isinstance(env.get("response"), str) and env["response"].strip():
        text = env["response"].strip()
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                data = None
    if data is None and "approve" in env:
        data = env
    if not isinstance(data, dict) or "approve" not in data:
        denied = env.get("denied_actions")
        why = f"tried tools {denied}" if denied else "empty response"
        return ReviewVerdict(False, [f"reviewer unavailable: {why}"], available=False, reviewers=[reviewer])

    issues = _issues(data.get("concerns"), reviewer)
    checklist = data.get("checklist") if isinstance(data.get("checklist"), dict) else {}
    claimed = bool(data.get("approve"))

    # A failed checklist item must count even if the model forgot to list it as a concern.
    has_serious = any(i.severity in ("blocker", "major") for i in issues)
    for key in CHECKLIST:
        item = checklist.get(key)
        if isinstance(item, dict) and item.get("ok") is False:
            if key in CHECKLIST_MINOR:
                if not any(key in i.problem for i in issues):
                    issues.append(Issue("minor", f"checklist '{key}' failed", evidence=str(item.get("evidence", "")),
                                        reviewer=reviewer))
            elif not has_serious:
                issues.append(Issue("major", f"checklist '{key}' failed", evidence=str(item.get("evidence", "")),
                                    reviewer=reviewer))
    # An approval with no checklist or no evidence at all is a rubber stamp, not a review.
    if checklist:
        missing = [k for k in CHECKLIST if not str((checklist.get(k) or {}).get("evidence", "")).strip()]
        if missing:
            issues.append(Issue("minor", f"no evidence given for: {', '.join(missing)}", reviewer=reviewer))
    elif claimed:
        issues.append(Issue("minor", "reviewer returned no checklist", reviewer=reviewer))

    serious = any(i.severity in ("blocker", "major") for i in issues)
    approve = claimed and not serious
    inconsistent = claimed != approve or (not claimed and not issues)
    if not claimed and not issues:
        issues.append(Issue("major", "rejected without stating a concern", reviewer=reviewer))
    return ReviewVerdict(
        approve=approve,
        summary=str(data.get("summary", "")),
        issues=issues,
        checklist={k: v for k, v in checklist.items() if isinstance(v, dict)},
        reviewers=[reviewer],
        inconsistent=inconsistent,
    )


def merge_verdicts(verdicts: list[ReviewVerdict]) -> ReviewVerdict:
    """Combine several reviewers: any "no" wins, issues are united, unavailable reviewers make it incomplete."""
    avail = [v for v in verdicts if v.available]
    if not avail:
        return replace(verdicts[0], reviewers=[r for v in verdicts for r in v.reviewers])
    issues = [i for v in avail for i in v.issues]
    reasons = [r for v in avail for r in v.incomplete_reasons]
    reasons += [f"reviewer {', '.join(v.reviewers)} unavailable" for v in verdicts if not v.available]
    summary = "\n".join(f"[{', '.join(v.reviewers) or 'reviewer'}] {v.summary}" for v in avail) if len(avail) > 1 \
        else avail[0].summary
    return ReviewVerdict(
        approve=all(v.approve for v in avail),
        summary=summary,
        issues=issues,
        checklist=avail[-1].checklist,
        complete=not reasons,
        incomplete_reasons=reasons,
        reviewers=[r for v in verdicts for r in v.reviewers],
        inconsistent=any(v.inconsistent for v in avail),
    )


# ------------------------------------------------------------ review context
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


def changed_lines_by_file(diff_u0: str) -> dict[str, set[int]]:
    """New-file line numbers touched per file, from `git diff -U0` output."""
    out: dict[str, set[int]] = {}
    current = None
    for line in diff_u0.splitlines():
        if line.startswith("+++ "):
            path = line[4:].strip()
            current = path[2:] if path.startswith("b/") else (None if path == "/dev/null" else path)
            if current:
                out.setdefault(current, set())
            continue
        m = _HUNK_RE.match(line)
        if m and current:
            start, count = int(m.group(1)), int(m.group(2) or 1)
            # a pure deletion (count 0) still points at the surrounding function
            out[current].update(range(start, start + max(count, 1)))
    return out


def changed_functions(source: str, lines: set[int]) -> list[tuple[str, int, int]]:
    """(qualified name, start, end) of the innermost functions/classes that contain a changed line."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found: dict[str, tuple[int, int]] = {}

    def visit(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                start = min([d.lineno for d in child.decorator_list] + [child.lineno])
                end = child.end_lineno or child.lineno
                if lines & set(range(start, end + 1)):
                    inner_before = len(found)
                    visit(child, name + ".")
                    # keep a class only if no method inside it was matched; keep functions always
                    if isinstance(child, ast.ClassDef) and len(found) > inner_before:
                        continue
                    found[name] = (start, end)

    visit(tree)
    return [(n, a, b) for n, (a, b) in sorted(found.items(), key=lambda kv: kv[1][0])]


def build_review_context(worktree: Path, base_sha: str, max_chars: int, skip=lambda p: False) -> str:
    """Full post-change source of changed functions plus a few call sites of each, within a char budget."""
    from foreman import gitops

    try:
        diff_u0 = gitops.git("diff", "-U0", f"{base_sha}..HEAD", "--", "*.py", cwd=worktree)
    except gitops.GitError:
        return "(context unavailable)"
    blocks: list[str] = []
    names: list[tuple[str, str]] = []  # (short name, defining file)
    for path, lines in changed_lines_by_file(diff_u0).items():
        if skip(path):
            continue
        f = worktree / path
        if not f.exists():
            continue
        src = f.read_text(encoding="utf-8", errors="replace")
        src_lines = src.splitlines()
        for qual, a, b in changed_functions(src, lines):
            body = "\n".join(f"{n:>5} {src_lines[n - 1]}" for n in range(a, min(b, len(src_lines)) + 1))
            blocks.append(f"### {path} :: {qual} (lines {a}-{b})\n{body}")
            short = qual.rsplit(".", 1)[-1]
            if not short.startswith("__"):
                names.append((short, path))

    callers: list[str] = []
    for short, defined_in in names:
        # names defined in several files (main, build_parser, …) give misleading call sites: skip them
        defs = gitops.git("grep", "-l", "-E", "-e", rf"^\s*(async\s+)?def {re.escape(short)}\(", "--", "*.py",
                          cwd=worktree, check=False)
        if len([d for d in defs.splitlines() if d.strip()]) > 1:
            continue
        try:
            hits = gitops.git("grep", "-n", "-E", "-e", rf"(^|[^A-Za-z0-9_]){re.escape(short)}\(", "--", "*.py",
                              cwd=worktree, check=False)
        except gitops.GitError:
            continue
        shown = 0
        for hit in hits.splitlines():
            path, _, rest = hit.partition(":")
            lineno, _, code = rest.partition(":")
            if path == defined_in or skip(path) or re.match(r"\s*(async\s+)?def\s", code):
                continue
            callers.append(f"- {path}:{lineno}: {code.strip()[:200]}")
            shown += 1
            if shown >= 5:
                break
    if callers:
        blocks.append("### Call sites of changed functions (outside their own file, max 5 each)\n" + "\n".join(callers))
    if not blocks:
        return "(no Python functions changed)"

    out, used = [], 0
    for b in blocks:
        if used + len(b) > max_chars:
            out.append(f"[context truncated: {len(blocks) - len(out)} more block(s) omitted]")
            break
        out.append(b)
        used += len(b)
    return "\n\n".join(out)


def _split_file_block(block: str, limit: int) -> list[str]:
    """Split one file's diff into pieces of at most ``limit`` chars, at hunk boundaries when possible.

    Every piece repeats the file header, so each part of a review names the file it shows. Nothing is dropped:
    a single line longer than the limit (minified code) becomes its own piece and is cut only there.
    """
    if len(block) <= limit:
        return [block]
    lines = block.splitlines(keepends=True)
    # The header ends before the first hunk; without a hunk header ("@@") it ends after the "+++" line (or the
    # "diff --git" line), so the content is never mistaken for header and dropped.
    first_hunk = next((i for i, l in enumerate(lines) if l.startswith("@@")), None)
    if first_hunk is None:
        plus = next((i for i, l in enumerate(lines[:6]) if l.startswith("+++ ")), None)
        first_hunk = plus + 1 if plus is not None else 1
    header = "".join(lines[:first_hunk])
    body = lines[first_hunk:]
    room = max(limit - len(header) - 200, 1000)
    pieces: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for line in body:
        boundary = line.startswith("@@")
        if cur and (size + len(line) > room or (boundary and size > room * 0.75)):
            pieces.append(cur)
            cur, size = [], 0
        if len(line) > room:
            line = line[:room] + f"[line cut: {len(line) - room} more chars]\n"
        cur.append(line)
        size += len(line)
    if cur:
        pieces.append(cur)
    n = len(pieces)
    out = []
    for k, piece in enumerate(pieces, 1):
        cont = "" if piece[0].startswith("@@") else "@@ (continued) @@\n"
        out.append(f"{header}# [part {k}/{n} of this file]\n{cont}{''.join(piece)}")
    return out


def review_chunks(diff: str, policy: Policy) -> tuple[list[str], str | None]:
    """Cut the PR diff into parts a reviewer sees in full: nothing is truncated silently (F-08).

    Fixtures/data files are listed by name instead of inlined. A file larger than ``max_file_diff_chars`` is split
    into pieces; pieces are packed in order into parts that fit ``max_diff_chars`` together with their header.
    Returns the parts and, when more than ``max_review_parts`` would be needed, the reason the review is
    incomplete (only the first parts are reviewed).
    """
    from foreman.diffstat import _match

    s = policy.reviewer
    blocks, omitted, files = [], [], []
    for block in re.split(r"(?m)^(?=diff --git )", diff):
        if not block.strip():
            continue
        m = re.match(r"diff --git a/(.*?) b/(.*)", block)
        path = m.group(2) if m else "?"
        body = block.splitlines()
        added = sum(1 for l in body if l.startswith("+") and not l.startswith("+++"))
        removed = sum(1 for l in body if l.startswith("-") and not l.startswith("---"))
        # golden expectations are the reviewable output of the change: always inlined (F-09), even under a
        # summarized fixtures folder
        if s.summarize_paths and _match(path, s.summarize_paths) and not _match(path, policy.golden_paths):
            omitted.append(f"- {path} (+{added} -{removed})")
            continue
        files.append(f"- {path} (+{added} -{removed})")
        blocks.append(block)

    omitted_note = ""
    if omitted:
        omitted_note = ("\n# Content omitted on purpose (fixtures/data files, reviewed by a human; secrets are "
                        "scanned mechanically). Files:\n" + "\n".join(omitted) + "\n")
    shown_files = files if len(files) <= 60 else files[:60] + [f"- … and {len(files) - 60} more files"]
    file_list = "\n".join(shown_files)

    def part_header(i: int, n: int) -> str:
        return (f"# REVIEW PART {i} OF {n}. The diff of this PR is too large for one review, so it is reviewed in "
                f"{n} parts with the same spec; each part is shown IN FULL. Review this part completely. If a "
                f"concern depends on code in another part, still report it and name that file. Files in the whole "
                f"PR:\n{file_list}\n\n")

    whole = "".join(blocks) + omitted_note
    if len(whole) <= s.max_diff_chars and all(
            not s.max_file_diff_chars or len(b) <= s.max_file_diff_chars for b in blocks):
        return [whole], None

    # room left for diff text in one part: the header (with a 3-digit part count) and the omitted list go first
    budget = s.max_diff_chars - len(part_header(999, 999)) - len(omitted_note) - 200
    budget = max(budget, 2000)
    per_file = min(s.max_file_diff_chars or budget, budget)
    pieces = [piece for b in blocks for piece in _split_file_block(b, per_file)]

    parts: list[str] = []
    cur = ""
    for piece in pieces:
        if cur and len(cur) + len(piece) > budget:
            parts.append(cur)
            cur = ""
        cur += piece
    if cur or not parts:
        parts.append(cur)

    limit = max(s.max_review_parts, 1)
    incomplete = None
    if len(parts) > limit:
        incomplete = (f"diff needs {len(parts)} review parts, only {limit} reviewed (max_review_parts): "
                      f"the PR is too large to review in full")
        parts = parts[:limit]
    n = len(parts)
    return [part_header(i, n) + part + (omitted_note if i == 1 else "") for i, part in enumerate(parts, 1)], \
        incomplete


def build_reviewer_prompt(
    pr: RoadmapPR, spec: str, diff: str, max_diff_chars: int, context: str = "", checks: str = "",
    living_docs: str = "", previous: str = "", project_context: str = "",
) -> tuple[str, bool]:
    template = (PROMPTS_DIR / "reviewer.md").read_text(encoding="utf-8")
    truncated = len(diff) > max_diff_chars
    shown = diff[:max_diff_chars]
    note = ""
    if truncated:
        shown += f"\n\n[diff truncated: {len(diff) - max_diff_chars} more chars not shown]"
        note = " — TRUNCATED, you are not seeing the whole change"
    prompt = template.format(
        pr_id=pr.id, title=pr.title, spec=spec, diff=shown, diff_note=note,
        context=context or "(none)", checks=checks or "(not provided)",
        living_docs=living_docs or "(none configured)", previous=previous,
        project_context=project_context or "(no project context configured: foreman.yaml context_file)",
    )
    return prompt, truncated


def run_reviewer(
    pr: RoadmapPR,
    spec: str,
    diff: str,
    policy: Policy,
    worktree: Path,
    log_path: Path,
    context: str = "",
    checks: str = "",
    model: str | None = None,
    previous: str = "",
) -> tuple[ReviewVerdict, dict[str, int] | None]:
    s = policy.reviewer
    if model:
        s = replace(s, model=model, effort=None)
    from foreman import docs_rules

    living = ", ".join(f"`{d}`" for d in docs_rules.living(policy))
    prompt, truncated = build_reviewer_prompt(pr, spec, diff, s.max_diff_chars, context, checks, living, previous,
                                               project_context=policy.project_context)
    cmd = _base_cmd(s, prompt, "plan", disable_slash=False)
    cmd += ["--json-schema", json.dumps(REVIEW_SCHEMA), "--print-timeout", f"{s.timeout}s"]
    if s.sandbox:
        cmd.append("--sandbox")
    name = s.model or "agy default"

    total: dict[str, int] = {}
    verdict = ReviewVerdict(False, ["reviewer not run"], available=False, reviewers=[name])
    for attempt in (1, 2):  # one retry if the model tried to use tools / returned nothing
        res = proc.run(cmd, cwd=worktree, timeout=s.timeout + 60,
                       log_path=log_path.with_name(f"{log_path.stem}-{attempt}{log_path.suffix}"),
                       on_tick=lambda t: _log.info("[%s] ⏳ reviewer %s %s", pr.id, name, proc.fmt_duration(t)),
                       tick_every=30)
        for k, v in (usage_of(res.output) or {}).items():
            if isinstance(v, int):
                total[k] = total.get(k, 0) + v
        if res.timed_out:
            verdict = ReviewVerdict(False, ["reviewer unavailable: timed out"], available=False, reviewers=[name])
            continue
        verdict = parse_review(res.output, reviewer=name)
        if verdict.available:
            break
    if truncated and verdict.available:
        verdict.complete = False
        verdict.incomplete_reasons.append(f"diff truncated at {s.max_diff_chars} chars for {name}")
    return verdict, (total or None)


# ------------------------------------------------------------ spec refresh
def build_spec_refresh_prompt(pr: RoadmapPR, spec: str, context: str, notes: str, policy: Policy) -> str:
    template = (PROMPTS_DIR / "spec_refresh.md").read_text(encoding="utf-8")
    return template.format(pr_id=pr.id, title=pr.title, spec_id=pr.spec_id, spec=spec, context=context,
                           notes=notes, roadmap_md=_rel(policy.roadmap_md, policy.repo_root))


def run_spec_refresh(
    pr: RoadmapPR, spec: str, context: str, notes: str, policy: Policy, worktree: Path, log_path: Path,
):
    """Ask the refresher model whether the spec still matches the code. Never raises: failures are 'unavailable'."""
    from foreman import spec_refresh

    s = policy.spec_refresh
    if s is None:
        return spec_refresh.SpecRefresh("unavailable", changes=["spec refresh is not configured"]), None
    try:
        prompt = build_spec_refresh_prompt(pr, spec, context, notes, policy)
        cmd = _base_cmd(s, prompt, "plan", disable_slash=False)
    except AgentError as e:
        return spec_refresh.SpecRefresh("unavailable", changes=[str(e)]), None
    cmd += ["--json-schema", json.dumps(spec_refresh.SCHEMA), "--print-timeout", f"{s.timeout}s"]
    if s.sandbox:
        cmd.append("--sandbox")
    name = s.model or "agy default"
    total: dict[str, int] = {}
    result = spec_refresh.SpecRefresh("unavailable", changes=["spec refresher not run"])
    for attempt in (1, 2):  # one retry if the model returned nothing usable
        res = proc.run(cmd, cwd=worktree, timeout=s.timeout + 60,
                       log_path=log_path.with_name(f"{log_path.stem}-{attempt}{log_path.suffix}"),
                       on_tick=lambda t: _log.info("[%s] ⏳ spec refresh %s %s", pr.id, name, proc.fmt_duration(t)),
                       tick_every=30)
        for k, v in (usage_of(res.output) or {}).items():
            if isinstance(v, int):
                total[k] = total.get(k, 0) + v
        if res.timed_out:
            result = spec_refresh.SpecRefresh("unavailable", changes=["spec refresher timed out"])
            continue
        result = spec_refresh.parse(envelope(res.output))
        if result.status != "unavailable":
            break
    return result, (total or None)


# ------------------------------------------------------------ revisions (F-09)
NOT_FIXED = "NOT FIXED:"


def previous_review_section(revision: int, concerns: list[str], note: str | None, files: list[str] | None) -> str:
    """Reviewer prompt section for a revision: the owner's notes, the previous blocker/major concerns and the
    files this revision changed. Empty for a first review."""
    serious = [c for c in concerns or [] if c.startswith(("[blocker]", "[major]"))] if revision >= 1 else []
    if not (serious or note):
        return ""
    title = (f"## Previous review and owner notes (this is revision {revision} of the PR)" if revision >= 1
             else "## Owner notes for this PR")
    lines = [title, ""]
    if note:
        lines += ["Owner notes for this revision. They are decisions of the owner and override the specification "
                  "where the two conflict; do not report a conflict between them and the specification as a concern.",
                  "===== BEGIN OWNER NOTES =====", note.strip(), "===== END OWNER NOTES =====", ""]
    if serious:
        lines += ["Blocker/major concerns of the previous review:"] + [f"- {c}" for c in serious] + [""]
    if files:
        lines += ["Files changed by this revision: " + ", ".join(f"`{f}`" for f in files), ""]
    if revision < 1:
        return "\n".join(lines) + "\n"
    lines += [
        "Rules for this review:",
        f"1. For each previous concern decide whether this revision fixed it. If not, report it again with the same "
        f"severity and start its problem text with \"{NOT_FIXED}\".",
        "2. Report a NEW blocker or major only for code this revision changed (files above). A new problem in code "
        "this revision did not touch is at most minor: it was there in the previous review too.",
        "3. Do not repeat concerns that were fixed.",
        "",
    ]
    return "\n".join(lines) + "\n"


def limit_to_revision(verdict: ReviewVerdict, files: list[str]) -> ReviewVerdict:
    """Enforce rule 2 of previous_review_section deterministically: a new major outside the files a revision
    changed becomes minor. Blockers and 'NOT FIXED' concerns stay. Checklist-derived majors follow the others."""
    if not verdict.available or not files:
        return verdict
    changed = set(files)
    outside = " (outside the files this revision changed: not blocking, F-09)"
    issues = []
    for i in verdict.issues:
        real = i.severity == "major" and not i.problem.startswith("checklist '")
        if real and not i.problem.startswith(NOT_FIXED) and i.file and i.file not in changed:
            issues.append(replace(i, severity="minor", problem=i.problem + outside))
        else:
            issues.append(i)
    if not any(i.severity in ("blocker", "major") and not i.problem.startswith("checklist '") for i in issues):
        issues = [replace(i, severity="minor", problem=i.problem + outside)
                  if i.severity == "major" and i.problem.startswith("checklist '") else i for i in issues]
    serious = any(i.severity in ("blocker", "major") for i in issues)
    return replace(verdict, issues=issues, concerns=[i.text() for i in issues], approve=not serious)
