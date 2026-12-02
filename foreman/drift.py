"""Drift: differences between the desired and the actual state of the project (docs/features/F-01-drift.md).

Desired state: roadmap.yaml, release tags, documented settings, accepted exceptions (foreman.yaml drift:).
Actual state: git history, the production checkout and its .env, foreman's own bookkeeping.

Read-only by construction: only read-only git commands and file reads. Values from the production .env are
read only for keys listed in drift.expect_env, so secrets never reach the output. The one exception is
drift.watch (F-11): it runs the project's own metrics command, which may refresh the project's metrics store.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from pathlib import Path
from typing import Any, Callable

import yaml

from foreman import docs_status, gitops, watch
from foreman.backlog import Backlog
from foreman.config import Policy
from foreman.state import IN_FLIGHT, State

SEVERITIES = ("red", "warn", "info")
ICON = {"red": "🔴", "warn": "🟡", "info": "ℹ️"}
AREAS = ("cycle", "prod", "watch", "manual", "env", "flags", "docs", "workspace")
STALE_STATE_DAYS = 7
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DriftConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Finding:
    id: str          # stable, e.g. "manual:e7480ee"; drift.accepted refers to it
    severity: str    # red | warn | info
    area: str        # one of AREAS
    title: str
    detail: str = ""
    action: str = ""


@dataclass(frozen=True)
class Accepted:
    id: str          # finding id, fnmatch patterns allowed ("manual:*")
    reason: str
    until: date | None = None

    def active(self, today: date) -> bool:
        return self.until is None or today <= self.until

    def matches(self, finding_id: str) -> bool:
        return fnmatch.fnmatchcase(finding_id, self.id)


@dataclass(frozen=True)
class DriftConfig:
    prod_path: Path | None = None
    code_paths: tuple[str, ...] = ()
    manual_since: str | None = None
    env_docs: tuple[str, ...] = ()
    expect_env: dict[str, str] = field(default_factory=dict)
    undeployed_days: int = 3
    accepted: tuple[Accepted, ...] = ()
    watch: dict[str, Any] = field(default_factory=dict)  # F-11: metrics per release (watch.py)


def load_config(policy: Policy) -> DriftConfig:
    raw = policy.drift or {}
    accepted = []
    for i, entry in enumerate(raw.get("accepted") or []):
        if not isinstance(entry, dict) or not entry.get("id"):
            raise DriftConfigError(f"drift.accepted[{i}]: 'id' is required")
        if not str(entry.get("reason") or "").strip():
            raise DriftConfigError(f"drift.accepted[{i}] ({entry['id']}): 'reason' is required")
        until = entry.get("until")
        if until is not None and not isinstance(until, date):
            try:
                until = date.fromisoformat(str(until))
            except ValueError as e:
                raise DriftConfigError(f"drift.accepted[{i}] ({entry['id']}): until must be YYYY-MM-DD") from e
        accepted.append(Accepted(str(entry["id"]), str(entry["reason"]).strip(), until))
    since = raw.get("manual_since")
    if isinstance(since, float):
        raise DriftConfigError("drift.manual_since was read as a number: quote the sha in foreman.yaml")
    prod = raw.get("prod_path")
    return DriftConfig(
        prod_path=(policy.repo_root / prod).resolve() if prod else None,
        code_paths=tuple(raw.get("code_paths") or ()),
        manual_since=str(since) if since else None,
        env_docs=tuple(raw.get("env_docs") or ()),
        expect_env={str(k): str(v) for k, v in (raw.get("expect_env") or {}).items()},
        undeployed_days=int(raw.get("undeployed_days", 3)),
        accepted=tuple(accepted),
        watch=watch.settings(raw["watch"]) if (raw.get("watch") or {}).get("cmd") else {},
    )


def matches_paths(path: str, patterns: tuple[str, ...]) -> bool:
    """'dir/' matches everything below dir; anything else is an exact path or an fnmatch pattern."""
    for pat in patterns:
        if pat.endswith("/"):
            if path.startswith(pat):
                return True
        elif path == pat or fnmatch.fnmatchcase(path, pat):
            return True
    return False


def _git(cwd: Path, *args: str) -> str:
    return gitops.git(*args, cwd=cwd, check=False)


# ---------------------------------------------------------------------------------------------- context
class Context:
    """Lazily collected actual state, shared by the checks."""

    def __init__(self, policy: Policy, backlog: Backlog, cfg: DriftConfig, now: datetime | None = None):
        self.policy = policy
        self.backlog = backlog
        self.cfg = cfg
        self.repo = policy.repo_root
        self.base = policy.base_branch
        self.now = now or datetime.now(timezone.utc)

    @cached_property
    def base_sha(self) -> str:
        return _git(self.repo, "rev-parse", self.base)

    @cached_property
    def merged(self) -> dict[str, datetime]:
        return gitops.merged_prs(self.repo, self.base)

    @cached_property
    def merged_commits(self) -> dict[str, str]:
        return gitops.merged_commits(self.repo, self.base)

    @cached_property
    def release_tags(self) -> list[tuple[str, str, datetime]]:
        return gitops.release_tags(self.repo, self.policy.release_tag_pattern)

    @cached_property
    def released(self) -> dict[str, datetime] | None:
        if self.policy.soak_from != "release":
            return None
        return gitops.released_prs(self.repo, self.base, self.policy.release_tag_pattern)

    # production checkout
    @cached_property
    def prod_ok(self) -> bool:
        p = self.cfg.prod_path
        return bool(p and (p / ".git").exists())

    @cached_property
    def prod_head(self) -> str:
        return _git(self.cfg.prod_path, "rev-parse", "HEAD") if self.prod_ok else ""

    @cached_property
    def prod_tags(self) -> list[str]:
        if not self.prod_ok:
            return []
        out = _git(self.cfg.prod_path, "tag", "--points-at", "HEAD")
        return [t for t in out.splitlines() if fnmatch.fnmatchcase(t, self.policy.release_tag_pattern)]

    @cached_property
    def prod_head_known(self) -> bool:
        """The production commit exists in this repository (otherwise ancestry cannot be checked)."""
        return bool(self.prod_head) and _git(self.repo, "cat-file", "-t", self.prod_head) == "commit"

    def deployed(self, sha: str) -> bool:
        return self.prod_head_known and gitops.is_ancestor(self.repo, sha, self.prod_head)

    def first_tag_containing(self, sha: str) -> str | None:
        for name, tag_sha, _when in self.release_tags:
            if gitops.is_ancestor(self.repo, sha, tag_sha):
                return name
        return None

    def files_of(self, sha: str) -> list[str]:
        return _git(self.repo, "show", "--name-only", "--format=", sha).splitlines()


# ------------------------------------------------------------------------------------------------ checks
def check_prod(ctx: Context) -> list[Finding]:
    cfg = ctx.cfg
    if cfg.prod_path is None:
        return []
    if not ctx.prod_ok:
        return [Finding("prod:unreachable", "info", "prod", f"production checkout not found: {cfg.prod_path}",
                        action="production checks skipped; set drift.prod_path")]
    out: list[Finding] = []
    head = ctx.prod_head
    if not ctx.prod_tags:
        out.append(Finding("prod:untagged", "red", "prod", f"production HEAD {head[:7]} is not on a release tag",
                           action="deploy a release: scripts/deploy.sh <rel-tag>"))
    # --no-optional-locks: plain `git status` may rewrite the index of the production checkout
    leftovers = [b.strip("*+ ") for b in _git(cfg.prod_path, "branch", "--list", "foreman/*").splitlines()]
    if (cfg.prod_path / ".foreman").exists() or leftovers:
        out.append(Finding("prod:foreman-run", "red", "prod", "foreman was run in the production checkout",
                           detail=", ".join(leftovers) or ".foreman/",
                           action="remove .foreman/, its worktrees and foreman/* branches there; run foreman only in "
                                  "the development repo"))
    dirty = _git(cfg.prod_path, "--no-optional-locks", "status", "--porcelain", "-uno").splitlines()
    if dirty:
        # gitops.git strips the output, so the first line may have lost its leading status column
        names = ", ".join(line.split(None, 1)[-1] for line in dirty[:10])
        out.append(Finding("prod:dirty", "red", "prod", f"{len(dirty)} tracked file(s) changed in production",
                           detail=names, action="move the change into a commit on main, then release and deploy"))
    if not ctx.prod_head_known:
        out.append(Finding("prod:unknown-commit", "info", "prod",
                           f"production commit {head[:7]} is not in this repository",
                           action="git fetch --tags; deployment checks skipped"))
        return out
    if ctx.release_tags:
        newest, newest_sha, _ = ctx.release_tags[-1]
        if not gitops.is_ancestor(ctx.repo, newest_sha, head):
            out.append(Finding(f"prod:not-deployed:{newest}", "warn", "prod",
                               f"release {newest} exists but production runs {', '.join(ctx.prod_tags) or head[:7]}",
                               action=f"scripts/deploy.sh {newest} (in the production checkout)"))
    limit = timedelta(days=cfg.undeployed_days)
    for pr_id, sha in ctx.merged_commits.items():
        if ctx.deployed(sha):
            continue
        when = ctx.merged.get(pr_id)
        if when and ctx.now - when > limit:
            days = (ctx.now - when).days
            out.append(Finding(f"prod:waiting:{pr_id}", "warn", "prod",
                               f"{pr_id} merged {days} days ago and is not in production",
                               action="scripts/release.sh, then scripts/deploy.sh"))
    ahead = _git(ctx.repo, "rev-list", f"{head}..{ctx.base_sha}").splitlines()
    if ahead:
        code = [s for s in ahead if any(matches_paths(f, cfg.code_paths) for f in ctx.files_of(s))]
        what = f"{len(code)} touch code paths" if code else "none touch code paths"
        detail = "\n".join(_git(ctx.repo, "log", "-1", "--format=%h %s", s) for s in code[:20])
        out.append(Finding("prod:behind", "info", "prod",
                           f"{ctx.base} is {len(ahead)} commit(s) ahead of production; {what}", detail=detail))
    return out


def check_watch(ctx: Context) -> list[Finding]:
    """F-11: the release in production against the newest earlier release with enough traffic."""
    cfg = ctx.cfg.watch
    if not cfg:
        return []
    names = [name for name, _sha, _when in ctx.release_tags]
    current = [t for t in ctx.prod_tags if t in names]
    if not current:
        return [Finding("watch:no-release", "info", "watch", "production is not on a known release tag: "
                        "nothing to compare")]
    cur = max(current, key=names.index)
    idx = names.index(cur)
    earlier = names[max(0, idx - int(cfg["lookback"])):idx]
    if not earlier:
        return [Finding(f"watch:{cur}", "info", "watch", f"{cur} is the first release: nothing to compare with")]
    try:
        data = watch.fetch(cfg, ctx.repo, earlier + [cur])
    except watch.WatchError as e:
        return [Finding("watch:failed", "warn", "watch", f"the metrics command failed: {e}",
                        action=f"run it by hand: {cfg['cmd']}")]
    comp = watch.compare(cur, earlier, data, cfg)
    if comp.previous is None:
        return [Finding(f"watch:{cur}", "info", "watch", f"{cur}: {comp.note}")]
    vs = f"{cur} vs {comp.previous}"
    table = "\n".join(c.text() for c in comp.changes)
    out = [Finding(f"watch:regressed:{cur}:{c.metric}", "warn", "watch", f"{vs}: {c.text()}",
                   detail=table,
                   action="check the project report for this release; if it is real, add it to docs/inbox.md "
                          "(or accept it in drift.accepted with a reason)")
           for c in comp.regressions]
    better = sum(1 for c in comp.changes if c.verdict == "better")
    out.append(Finding(f"watch:{cur}", "info", "watch",
                       f"{vs}: {len(comp.regressions)} worse, {better} better, "
                       f"{len(comp.changes) - len(comp.regressions) - better} unchanged or too few samples",
                       detail=table))
    return out


def check_manual(ctx: Context) -> list[Finding]:
    cfg = ctx.cfg
    if not cfg.manual_since:
        return [Finding("manual:not-configured", "info", "manual", "drift.manual_since is not set",
                        action="set it to the first commit from which manual changes must carry a trailer")]
    out = _git(ctx.repo, "log", f"{cfg.manual_since}..{ctx.base}", "--format=%x1e%H%x1f%s%x1f%B%x1f",
               "--name-only")
    findings = []
    for record in out.split("\x1e"):
        parts = record.split("\x1f")
        if len(parts) < 4:
            continue
        sha, subject, body, names = parts[0].strip(), parts[1], parts[2], parts[3]
        if gitops.is_traced(body):
            continue
        files = [n for n in names.splitlines() if n.strip()]
        touched = [f for f in files if matches_paths(f, cfg.code_paths)]
        if not touched:
            continue
        findings.append(Finding(f"manual:{sha[:7]}", "warn", "manual", f"{sha[:7]} {subject}",
                                detail=", ".join(touched[:10]),
                                action="add 'Foreman-Manual: <reason>' next time, or accept it in drift.accepted"))
    return findings


def read_env_keys(path: Path, want_values: set[str]) -> tuple[list[str], dict[str, str]]:
    """Key names of a .env file, and values only for `want_values` (never anything else)."""
    keys: list[str] = []
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        if not _KEY_RE.match(key):
            continue
        keys.append(key)
        if key in want_values:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            values[key] = value
    return keys, values


def sample_keys(path: Path) -> list[str]:
    """Keys a .env.sample defines, commented-out ones included ('# KEY=value')."""
    out = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*#?\s*([A-Z_][A-Z0-9_]*)=", raw)
        if m:
            out.append(m.group(1))
    return out


def check_env(ctx: Context) -> list[Finding]:
    cfg = ctx.cfg
    if not ctx.prod_ok:
        return []
    env = cfg.prod_path / ".env"
    if not env.exists():
        return [Finding("env:no-file", "info", "env", "production has no .env file")]
    keys, values = read_env_keys(env, set(cfg.expect_env))
    docs = [(d, (ctx.repo / d).read_text(encoding="utf-8")) for d in cfg.env_docs if (ctx.repo / d).exists()]
    out: list[Finding] = []
    for key in sorted(set(keys)):
        if docs and not any(re.search(rf"\b{re.escape(key)}\b", text) for _d, text in docs):
            out.append(Finding(f"env-undocumented:{key}", "warn", "env",
                               f"{key} is set in production but documented nowhere",
                               action=f"describe it in {cfg.env_docs[0]}"))
    for key, expected in sorted(cfg.expect_env.items()):
        actual = values.get(key)
        if actual is None:
            out.append(Finding(f"env-value:{key}", "red", "env", f"{key} is not set in production",
                               detail=f"expected {expected}", action="set it in the production .env"))
        elif actual != expected:
            out.append(Finding(f"env-value:{key}", "red", "env", f"{key}={actual} in production",
                               detail=f"expected {expected}", action="fix the production .env or drift.expect_env"))
    sample = next((ctx.repo / d for d in cfg.env_docs if d.endswith(".env.sample")), None)
    if sample and sample.exists():
        unset = sorted(set(sample_keys(sample)) - set(keys))
        if unset:
            out.append(Finding("env-defaults", "info", "env",
                               f"{len(unset)} setting(s) from {sample.name} are not set in production: defaults apply",
                               detail=", ".join(unset)))
    return out


def check_flags(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    merged = ctx.merged
    items = ctx.backlog.in_file_order()
    for pr in items:
        if pr.id in merged and pr.dormant:
            enforcers = [p.id for p in items if pr.id in p.depends_on and p.change_type == "enforce"]
            pending = [e for e in enforcers if e not in merged]
            if not enforcers:
                tail = "no roadmap PR switches it on"
            elif pending:
                tail = f"switched on by {', '.join(pending)} (not merged)"
            else:
                continue
            out.append(Finding(f"flag:dormant:{pr.id}", "info", "flags", f"{pr.id} merged with {pr.dormant}; {tail}"))
    for pr in items:
        if pr.id in merged or not pr.soak_days or any(d not in merged for d in pr.depends_on):
            continue
        reasons = ctx.backlog.blockers(pr, merged, ctx.now, ctx.released)
        if not reasons:
            if pr.manual_only:
                out.append(Finding(f"soak:ready:{pr.id}", "warn", "flags",
                                   f"{pr.id} is ready: soak passed, waits for you ({pr.title})",
                                   action=f"foreman run --pr {pr.id}"))
            continue
        out.append(Finding(f"soak:waiting:{pr.id}", "info", "flags", f"{pr.id}: {'; '.join(reasons)}"))
    return out


def _is_linked(ctx: Context, target: Path) -> bool:
    """A markdown link to the file from another doc or README, or a mention in the roadmap / foreman config.

    Plain mentions in prose do not count, and neither does foreman.yaml's own drift: section (an accepted
    finding names the file it accepts).
    """
    link = re.compile(rf"\]\([^)\s]*{re.escape(target.name)}")
    mds = [p for p in (ctx.repo / "docs").rglob("*.md") if p != target] + [ctx.repo / "README.md"]
    for p in mds:
        if p.exists() and link.search(p.read_text(encoding="utf-8", errors="replace")):
            return True
    if ctx.policy.roadmap_yaml.exists() and target.name in ctx.policy.roadmap_yaml.read_text(encoding="utf-8"):
        return True
    cfg = ctx.repo / "foreman.yaml"
    if cfg.exists():
        raw = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        raw.pop("drift", None)
        if target.name in json.dumps(raw):
            return True
    return False


def check_docs(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    if docs_status.blocks(ctx.policy):
        stale = docs_status.sync(ctx.policy, ctx.backlog, ref=ctx.base, check=True)
        if stale:
            names = ", ".join(str(p.relative_to(ctx.repo)) for p in stale)
            out.append(Finding("docs:stale", "red", "docs", "generated status blocks are out of date",
                               detail=names, action="foreman docs"))
    docs = ctx.repo / "docs"
    changes = docs_status.changes_dir(ctx.policy)
    if docs.is_dir():
        for p in sorted(docs.rglob("*.md")):
            if changes and changes in p.parents:
                continue
            if not _is_linked(ctx, p):
                rel = p.relative_to(ctx.repo)
                out.append(Finding(f"docs-orphan:{rel}", "info", "docs", f"{rel} is not linked from any doc",
                                   action="link it from the doc it belongs to, or move it"))
    return out


def _git_locks(repo: Path) -> list[str]:
    gitdir = repo / ".git"
    if not gitdir.is_dir():
        return []
    found = []
    for root, dirs, files in os.walk(gitdir):
        dirs[:] = [d for d in dirs if d != "objects"]
        found += [str(Path(root, f).relative_to(repo)) for f in files if f.endswith(".lock")]
    return found


def check_workspace(ctx: Context) -> list[Finding]:
    out: list[Finding] = []
    state = State(ctx.policy.state_file) if ctx.policy.state_file.exists() else None
    entries = state.data.get("prs", {}) if state else {}
    for pr_id, e in entries.items():
        status = e.get("status")
        if status not in IN_FLIGHT:
            continue
        if pr_id in ctx.merged:
            out.append(Finding(f"ws:stale-state:{pr_id}", "warn", "workspace",
                               f"{pr_id} is '{status}' in state.json but already merged",
                               action=f"foreman reject {pr_id} (or edit .foreman/state.json)"))
            continue
        try:
            updated = datetime.fromisoformat(e.get("updated", ""))
        except ValueError:
            continue
        if ctx.now - updated > timedelta(days=STALE_STATE_DAYS):
            out.append(Finding(f"ws:stale-state:{pr_id}", "warn", "workspace",
                               f"{pr_id} has been '{status}' since {updated:%Y-%m-%d}",
                               action=f"approve or reject {pr_id}"))
    wt = ctx.policy.worktrees_dir
    if wt.is_dir():
        for d in sorted(p for p in wt.iterdir() if p.is_dir()):
            if entries.get(d.name, {}).get("status") not in IN_FLIGHT:
                out.append(Finding(f"ws:orphan-worktree:{d.name}", "info", "workspace",
                                   f"worktree {d.name} has no PR in flight",
                                   action=f"git worktree remove {d}"))
    locks = _git_locks(ctx.repo)
    if locks:
        out.append(Finding("ws:git-lock", "warn", "workspace", f"{len(locks)} git lock file(s)",
                           detail=", ".join(locks[:10]),
                           action="make sure no git process runs, then delete them"))
    return out


def check_cycle(ctx: Context) -> list[Finding]:
    """The approved cycle (docs/features/F-04-cycles.md): overdue, ready to close, invalid plan files."""
    from foreman import cycles

    try:
        all_ = cycles.all_cycles(ctx.policy)
        act = cycles.active(all_)
    except cycles.CycleError as e:
        return [Finding("cycle:invalid", "red", "cycle", str(e), action="fix docs/cycles/<id>/plan.md")]
    if not act:
        if all_:
            return [Finding("cycle:none-approved", "info", "cycle", "no approved cycle: only urgent PRs run",
                            action="foreman cycle status")]
        return []
    where = deployment_column(ctx.policy, ctx.backlog, ctx.now)
    today = ctx.now.astimezone().date()  # local calendar day, like the cycle deadline
    why = cycles.close_reason(act, where, today)
    if why and act.deadline and today > act.deadline:
        return [Finding(f"cycle:overdue:{act.id}", "warn", "cycle", f"cycle {act.id}: {why}",
                        action=f"foreman cycle close {act.id}")]
    if why:
        return [Finding(f"cycle:done:{act.id}", "info", "cycle", f"cycle {act.id}: {why}",
                        action=f"foreman cycle close {act.id}")]
    return []


CHECKS: tuple[Callable[[Context], list[Finding]], ...] = (
    check_cycle, check_prod, check_watch, check_manual, check_env, check_flags, check_docs, check_workspace,
)


# ------------------------------------------------------------------------------------------------ report
@dataclass
class Report:
    base: str
    base_sha: str
    prod_head: str
    prod_tags: list[str]
    findings: list[Finding]
    accepted: list[tuple[Finding, Accepted]]

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    @property
    def exit_code(self) -> int:
        return 1 if self.count("red") else 0


def run(policy: Policy, backlog: Backlog, now: datetime | None = None,
        checks: tuple[Callable[[Context], list[Finding]], ...] = CHECKS) -> Report:
    cfg = load_config(policy)
    ctx = Context(policy, backlog, cfg, now)
    raw: list[Finding] = []
    for check in checks:
        area = check.__name__.removeprefix("check_")
        try:
            raw += check(ctx)
        except Exception as e:  # one broken check must not hide the others
            raw.append(Finding(f"check-failed:{area}", "info", area if area in AREAS else "workspace",
                               f"check '{area}' failed: {type(e).__name__}: {e}"))
    today = ctx.now.date()
    active = [a for a in cfg.accepted if a.active(today)]
    findings, accepted, used = [], [], set()
    for f in raw:
        hit = next((a for a in active if a.matches(f.id)), None)
        if hit:
            accepted.append((f, hit))
            used.add(hit.id)
        else:
            findings.append(f)
    for a in active:
        if a.id not in used:
            findings.append(Finding(f"accepted:unused:{a.id}", "info", "workspace",
                                    f"drift.accepted entry '{a.id}' matches nothing",
                                    action="remove it from foreman.yaml"))
    order = {s: i for i, s in enumerate(SEVERITIES)}
    findings.sort(key=lambda f: (AREAS.index(f.area) if f.area in AREAS else len(AREAS), order[f.severity]))
    return Report(ctx.base, ctx.base_sha, ctx.prod_head, ctx.prod_tags, findings, accepted)


def render_text(report: Report, show_all: bool = False) -> str:
    prod = "prod not checked"
    if report.prod_head:
        prod = f"prod {', '.join(report.prod_tags) or 'untagged'} ({report.prod_head[:7]})"
    lines = [f"foreman drift   {report.base} {report.base_sha[:7]} · {prod}", ""]
    for area in AREAS:
        items = [f for f in report.findings if f.area == area]
        acc = [(f, a) for f, a in report.accepted if f.area == area] if show_all else []
        if not items and not acc:
            continue
        lines.append(area)
        for f in items:
            lines.append(f"  {ICON[f.severity]} {f.title}")
            if f.detail and (f.severity != "info" or show_all):
                lines += [f"     {d}" for d in f.detail.splitlines()]
            if f.action and f.severity != "info":
                lines.append(f"     → {f.action}")
        for f, a in acc:
            lines.append(f"  (accepted) {f.title} — {a.reason}")
        lines.append("")
    if not report.findings:
        lines.append("✓ no drift")
    lines.append(f"{report.count('red')} 🔴 · {report.count('warn')} warn · {report.count('info')} info"
                 f" · {len(report.accepted)} accepted")
    return "\n".join(lines)


def render_json(report: Report) -> str:
    data: dict[str, Any] = {
        "base": report.base,
        "base_sha": report.base_sha,
        "prod": {"head": report.prod_head, "tags": report.prod_tags},
        "findings": [asdict(f) for f in report.findings],
        "accepted": [{**asdict(f), "reason": a.reason, "until": a.until.isoformat() if a.until else None}
                     for f, a in report.accepted],
        "counts": {s: report.count(s) for s in SEVERITIES},
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- deployment view (foreman status)
def deployment_column(policy: Policy, backlog: Backlog, now: datetime | None = None) -> dict[str, str]:
    """PR id -> where it is: merged / <first release tag> / deployed, or the soak state of a follow-up."""
    ctx = Context(policy, backlog, load_config(policy), now)
    col: dict[str, str] = {}
    for pr in backlog:
        sha = ctx.merged_commits.get(pr.id)
        if sha:
            if ctx.deployed(sha):
                col[pr.id] = "deployed"
            else:
                col[pr.id] = ctx.first_tag_containing(sha) or "merged"
        elif pr.soak_days and all(d in ctx.merged for d in pr.depends_on):
            soak = [r for r in backlog.blockers(pr, ctx.merged, ctx.now, ctx.released) if r.startswith("soak until")]
            col[pr.id] = soak[0].split(" (")[0] if soak else ""
    return col
