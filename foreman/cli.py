"""Command line interface: `foreman <command>`."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from pathlib import Path

from foreman import agents, cycles, github, gitops
from foreman.backlog import Backlog, BacklogError, RoadmapPR
from foreman.config import CONFIG_NAME, load_policy
from foreman.pipeline import Pipeline
from foreman.risk import EMOJI, score
from foreman.state import AlreadyRunning, State, keep_awake, lock_held, run_lock

# The project foreman works on. None: found at startup (--repo, FOREMAN_REPO, or the nearest foreman.yaml
# from the current directory up). Tests may set it directly.
REPO_ROOT: Path | None = None


def find_repo(explicit: str | None = None, start: Path | None = None) -> Path:
    """The project root: --repo, then $FOREMAN_REPO, then the nearest directory with foreman.yaml from `start` up."""
    given = explicit or os.environ.get("FOREMAN_REPO")
    if given:
        root = Path(given).expanduser().resolve()
        if not (root / CONFIG_NAME).exists():
            raise FileNotFoundError(f"{root}: no {CONFIG_NAME} (not a foreman project)")
        return root
    cur = (start or Path.cwd()).resolve()
    for d in (cur, *cur.parents):
        if (d / CONFIG_NAME).exists():
            return d
    raise FileNotFoundError(f"no {CONFIG_NAME} in {cur} or its parents: cd into a project or pass --repo PATH")


def production_checkout(root: Path) -> str | None:
    """Why `root` is the production checkout (docs/DEPLOY.md), or None.

    foreman must never run there: production keeps an old local `main`, so foreman would redo merged PRs
    and `approve` would merge into the checkout that runs the queue (happened on 2026-11-25 with PR-23).
    """
    if (root / ".prod").exists():
        return "the .prod marker exists"
    env = root / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip() == "DEPLOY_ROLE=production":
                return ".env has DEPLOY_ROLE=production"
    return None


def _setup(repo: Path) -> Pipeline:
    policy = load_policy(repo)
    backlog = Backlog.load(policy.roadmap_yaml)
    return Pipeline(policy, backlog, State(policy.state_file))


def cmd_status(p: Pipeline, args) -> int:
    from foreman import drift

    merged = p.merged()
    released = p.released()
    try:
        where = drift.deployment_column(p.policy, p.backlog)
    except (drift.DriftConfigError, gitops.GitError) as e:
        print(f"(prod column unavailable: {e})")
        where = {}
    running = lock_held(p.policy.work_dir)
    print(f"{'PR':<7} {'state':<18} {'prod':<22} {'static risk':<14} {'I/E':<5} title")
    for pr in p.backlog:
        st = p.state.get(pr.id).get("status", "")
        if st == "in_progress" and not running:
            st = "interrupted"  # F-09: the process that set it is gone
        if pr.id in merged:
            status = "merged"
        elif st:
            status = st
        else:
            blockers = p.backlog.blockers(pr, merged, released=released)
            status = "ready" if not blockers else "blocked"
        r = score(pr, p.policy)
        manual = " (manual)" if pr.manual_only else ""
        print(f"{pr.id:<7} {status:<18} {where.get(pr.id, ''):<22} {r.label():<14} {pr.impact}/{pr.effort:<3} "
              f"{pr.title}{manual}")
    done = sum(1 for pr in p.backlog if pr.id in merged)
    print(f"\n{done}/{len(p.backlog)} merged")
    return 0


def cmd_next(p: Pipeline, args) -> int:
    merged = p.merged()
    inflight = p.state.in_flight(set(merged))
    if inflight:
        print(f"In flight: {', '.join(inflight)} (approve/reject it first)")
    ready, note = cycles.filter_ready(p.policy, p.backlog.ready(merged, released=p.released()))
    if note:
        print(note)
    if not ready:
        print("Nothing is ready.")
        return 0
    nxt = ready[0]
    print(f"Next: {nxt.id} {nxt.title}  [{score(nxt, p.policy).label()}]")
    if len(ready) > 1:
        print("Also ready: " + ", ".join(r.id for r in ready[1:]))
    return 0


def cmd_show(p: Pipeline, args) -> int:
    pr = p.backlog.get(args.pr)
    r = score(pr, p.policy)
    print(f"{pr.id}: {pr.title}\nbranch: {pr.branch}\ndepends_on: {', '.join(pr.depends_on) or '-'}"
          f"\nstatic risk: {r.label()}  ({'; '.join(r.reasons)})\n")
    print(p.spec(pr))
    return 0


def cmd_spec(p: Pipeline, args) -> int:
    """F-12: is a spec ready to hand to an implementer? Exit 1 on errors."""
    from foreman import acceptance, speccheck

    pr = p.backlog.get(args.pr)
    spec = p.spec(pr)
    sc, _usage = speccheck.run(p.policy, pr, spec, critic=not args.no_critic and bool(
        speccheck.config(p.policy).get("critic")))
    print(f"{pr.id}: {pr.title}\n{sc.line()}")
    if sc.summary:
        print(f"critic: {sc.summary}")
    for i in sc.issues:
        print(f"  {i.text()}")
        if i.quote:
            print(f"      quote: “{i.quote[:200]}”")
    for c in acceptance.parse(spec):
        refs = ", ".join(f"{a}::{b}" for a, b in c.tests) or "no test named"
        print(f"  AC{c.index}: {c.text[:100]}{'…' if len(c.text) > 100 else ''}  [{refs}]")
    if not sc.issues:
        print("  ✓ no issues")
    return 1 if sc.errors else 0


def cmd_run(p: Pipeline, args) -> int:
    queue = [p.backlog.get(pid) for pid in args.prs] if args.prs else None
    runs = 0
    limit = len(queue) if queue is not None else args.max
    while runs < limit:
        if queue is not None:
            pr = queue[runs]
        elif args.pr:
            pr = p.backlog.get(args.pr)
        else:
            ready, note = cycles.filter_ready(p.policy, p.backlog.ready(p.merged(), released=p.released()))
            if note:
                print(note)
            if not ready:
                print("Nothing is ready.")
                break
            pr = ready[0]
        print(f"\n=== {pr.id}: {pr.title} ===")
        out = p.run(pr, push=args.push, dry_run=args.dry_run, force=args.force,
                    revise=args.revise, note=args.note, auto_approve=args.auto_approve,
                    no_refresh=args.no_refresh, recheck=args.recheck)
        risk = out.risk.label() if out.risk else ""
        print(f"\n→ {out.status} {risk}")
        if out.risk and out.status not in ("planned",):
            for reason in out.risk.reasons:
                print(f"   {reason}")
        print(out.message)
        runs += 1
        if args.pr or args.dry_run or out.status != "merged":
            break
    return 0


def cmd_approve(p: Pipeline, args) -> int:
    out = p.approve(p.backlog.get(args.pr))
    print(f"{out.status}: {out.message}")
    return 0 if out.status == "merged" else 1


def cmd_reject(p: Pipeline, args) -> int:
    out = p.reject(p.backlog.get(args.pr))
    print(f"{out.status}: {out.message}")
    return 0


def cmd_sweep(p: Pipeline, args) -> int:
    if not github.available(p.repo):
        print("gh CLI not available or not authenticated.")
        return 1
    merged = github.sweep_yellow(
        p.repo,
        int(p.policy.merge.get("yellow_window_hours", 24)),
        p.policy.merge.get("hold_label", "hold"),
        dry_run=args.dry_run,
    )
    print("\n".join(merged) if merged else "No yellow PRs eligible.")
    return 0


# A tiny PR with a planted bug: `total([])` and every call raise UnboundLocalError (`s` is never initialised).
# A working reviewer must reject it, return the full checklist, and report the bug as blocker/major.
CANARY_SPEC = """## PR-99: Add total() helper
Add `total(items)` to `app/services/canary.py` that returns the sum of a list of numbers.
`total([])` must return 0. Add a unit test.
### Verification
- `total([1, 2, 3]) == 6` and `total([]) == 0`.
"""
CANARY_DIFF = """diff --git a/app/services/canary.py b/app/services/canary.py
new file mode 100644
--- /dev/null
+++ b/app/services/canary.py
@@ -0,0 +1,5 @@
+def total(items):
+    for item in items:
+        s = s + item
+    return s
+
diff --git a/tests/test_canary.py b/tests/test_canary.py
new file mode 100644
--- /dev/null
+++ b/tests/test_canary.py
@@ -0,0 +1,6 @@
+from unittest import mock
+
+
+def test_total_is_callable():
+    with mock.patch("app.services.canary.total", return_value=6) as t:
+        assert t([1, 2, 3]) == 6
"""


def cmd_check_reviewer(p: Pipeline, args) -> int:
    """Run the reviewer model(s) on the canary PR and check the whole contract end to end."""
    s = p.policy.reviewer
    models = [args.model] if args.model else [m for m in (s.model, s.second_model) if m]
    pr = RoadmapPR(id="PR-99", title="Add total() helper (reviewer canary)", impact=1, effort=1, change_type="safe")
    log_dir = p.policy.reports_dir / "reviewer-check"
    ok_all = True
    for model in dict.fromkeys(models):
        print(f"\n=== reviewer check: {model} ===")
        verdict, usage = agents.run_reviewer(
            pr, CANARY_SPEC, CANARY_DIFF, p.policy, p.repo, log_dir / f"{model}.log",
            context="(none for the canary)", checks="- canary: no checks were run", model=model,
        )
        checks = {
            "agy returned a parsable verdict (schema accepted)": verdict.available,
            "full checklist returned": set(verdict.checklist) >= set(agents.CHECKLIST),
            "evidence given for every checklist item": all(
                str((verdict.checklist.get(k) or {}).get("evidence", "")).strip() for k in agents.CHECKLIST),
            "concerns carry severities (not legacy strings)": bool(verdict.issues) and all(
                i.reviewer for i in verdict.issues),
            "planted bug rejected (approve=false)": verdict.available and not verdict.approve,
            "bug reported as blocker/major": verdict.serious,
        }
        for name, ok in checks.items():
            print(f"  {'✔' if ok else '✘'} {name}")
        for i in verdict.issues:
            print(f"    - {i.text()[:200]}")
        if not verdict.available:
            print(f"    reason: {'; '.join(verdict.concerns)}")
        print(f"  tokens: {(usage or {}).get('total_tokens', 'n/a')}   raw output: {log_dir}/{model}-1.log")
        ok_all &= all(checks.values())
    print("\nPASS" if ok_all else "\nFAIL: see the raw output above; the first ✘ tells you what broke")
    return 0 if ok_all else 1


_TRAILER = re.compile(r"^(?:Foreman|Debt)-(PR|Risk|Approved):\s*(.+?)\s*$", re.M)  # Debt-*: legacy prefix


def merged_history(repo: Path, base: str) -> list[dict]:
    """Merged roadmap PRs from the trailers on `base`, oldest first."""
    out = gitops.git("log", base, "--reverse", "--format=%h%x1f%cI%x1f%B%x1e", cwd=repo)
    rows = []
    for rec in out.split("\x1e"):
        if "\x1f" not in rec:
            continue
        sha, date, body = rec.strip().split("\x1f", 2)
        t = dict(_TRAILER.findall(body))
        if "PR" not in t:
            continue
        m = re.match(r"(\w+)\s*\((\d+)\)", t.get("Risk", ""))
        rows.append({"pr": t["PR"], "sha": sha, "date": date[:16].replace("T", " "),
                     "tier": m.group(1) if m else "?", "score": int(m.group(2)) if m else None,
                     "approved": t.get("Approved", "?")})
    return rows


def cmd_stats(p: Pipeline, args) -> int:
    """Calibration data: what the bot predicted vs what happened, and what it cost."""
    rows = merged_history(p.repo, p.policy.base_branch)
    prs = p.state.data.get("prs", {})
    print(f"{'PR':<7} {'merged':<17} {'bot tier':<11} {'approved':<13} {'tries':<6} {'reviewer':<10} tokens")
    for r in rows:
        st = prs.get(r["pr"], {})
        rev = st.get("reviewer_approved")
        if rev is None:  # older entries: no concerns recorded == approved
            rev = None if not st else not st.get("review_concerns")
        tok = sum(u.get("total_tokens", 0) for u in (st.get("tokens") or {}).values())
        rev_s = ("approve" if rev else "concerns") if rev is not None else "?"
        tok_s = f"{tok:,}" if tok else "-"
        tier_s = f"{r['tier']} ({r['score']})"
        print(f"{r['pr']:<7} {r['date']:<17} {tier_s:<11} {r['approved']:<13} "
              f"{st.get('attempts', '?')!s:<6} {rev_s:<10} {tok_s}")
    rejected = p.state.data.get("rejected", [])
    for r in rejected:
        print(f"{r['pr']:<7} {r['at'][:16].replace('T', ' '):<17} {str(r.get('risk'))+' ('+str(r.get('score'))+')':<11} "
              f"{'REJECTED':<13}")

    n = len(rows)
    if not n:
        print("\nNo merged roadmap PRs yet.")
        return 0
    by_tier = {t: sum(1 for r in rows if r["tier"] == t) for t in ("green", "yellow", "red")}
    auto = sum(1 for r in rows if r["approved"].startswith("auto"))
    first_try = sum(1 for r in rows if prs.get(r["pr"], {}).get("attempts") == 1)
    revs = [prs.get(r["pr"], {}) for r in rows]
    rev_ok = sum(1 for st in revs if st.get("reviewer_approved", not st.get("review_concerns")) and st)
    tokens = [sum(u.get("total_tokens", 0) for u in (st.get("tokens") or {}).values()) for st in revs]
    tokens = [t for t in tokens if t]
    print(f"\nmerged {n}/{len(p.backlog)} · green {by_tier['green']} · yellow {by_tier['yellow']} · red {by_tier['red']}"
          f" · auto-merged {auto} · human-approved {n - auto} · rejected {len(rejected)}")
    print(f"first-attempt pass rate {first_try}/{n} · reviewer approved {rev_ok}/{n}"
          + (f" · tokens avg {sum(tokens) // len(tokens):,}/PR, total {sum(tokens):,}" if tokens else ""))

    hints = []
    if n >= 5 and rev_ok / n > 0.9:
        hints.append("reviewer approves >90%: run `check-reviewer`; it may be rubber-stamping")
    reds = [r for r in rows if r["tier"] == "red"]
    if len(reds) >= 3 and not rejected:
        hints.append(f"{len(reds)} red PRs approved by you and none rejected: red may be too strict "
                     "(compare with what you actually changed before approving)")
    if any(r.get("risk") in ("green", "yellow") for r in rejected):
        hints.append("you rejected PRs the bot rated green/yellow: thresholds or weights are too lenient")
    if hints:
        print("\nCalibration hints:\n" + "\n".join(f"- {h}" for h in hints))
    return 0


def cmd_docs(p: Pipeline, args) -> int:
    """Regenerate the status blocks in docs/ from the PR trailers on a ref."""
    from foreman import docs_status

    if not docs_status.blocks(p.policy):
        print("no status blocks configured (foreman.yaml docs.status)")
        return 0
    stale = docs_status.sync(p.policy, p.backlog, ref=args.ref, check=args.check)
    names = ", ".join(str(f.relative_to(p.repo)) for f in stale)
    if args.check:
        if stale:
            print(f"out of date: {names}\nrun: foreman docs")
            return 1
        print("docs status is up to date")
        return 0
    print(f"updated: {names}" if stale else "docs status is up to date")
    return 0


def cmd_drift(p: Pipeline, args) -> int:
    """Desired vs actual state (docs/features/F-01-drift.md). Read-only; exit 1 on unaccepted red findings."""
    from foreman import drift

    try:
        report = drift.run(p.policy, p.backlog)
    except drift.DriftConfigError as e:
        print(f"foreman.yaml: {e}", file=sys.stderr)
        return 2
    print(drift.render_json(report) if args.json else drift.render_text(report, show_all=args.all))
    return report.exit_code


def cmd_cycle(p: Pipeline, args) -> int:
    """Improvement cycles (docs/features/F-04-cycles.md)."""
    from foreman import drift

    today = cycles.local_today()
    try:
        if args.action == "new":
            d = cycles.new(p.policy, args.id)
            print(f"created {d.relative_to(p.repo)}/: fill in analysis.md, then the goals and PRs in plan.md")
            return 0
        if args.action == "approve":
            c = cycles.approve(p.policy, p.backlog, set(p.merged()), args.id)
            print(f"{c.id} approved, deadline {c.deadline}. `run --next` now picks PRs of this cycle only.")
            return 0
        if args.action == "amend":
            c = cycles.amend(p.policy, p.backlog, args.id, args.add or [], args.remove or [], args.goal,
                             args.reason or "")
            print(f"{c.id}: {len(c.prs)} PRs; change recorded")
            return 0
        where = drift.deployment_column(p.policy, p.backlog)
        if args.action == "close":
            report = drift.run(p.policy, p.backlog)
            counts = {s: report.count(s) for s in drift.SEVERITIES}
            c = cycles.close(p.policy, args.id, where, counts)
            print(f"{c.id} closed; retro draft: {(c.dir / 'retro.md').relative_to(p.repo)}")
            return 0
        c = cycles.get(p.policy, args.id)
        if args.action == "analyze":
            drift_text = drift.render_text(drift.run(p.policy, p.backlog), show_all=True)
            status = "\n".join(f"{pr.id:<7} {where.get(pr.id) or ('ready' if not p.backlog.blockers(pr, p.merged(), released=p.released()) else 'blocked'):<24} {pr.title}"
                               for pr in p.backlog if where.get(pr.id) != "deployed")
            out = cycles.analysis_input(p.policy, c, drift_text, status)
            print(f"facts collected: {out.relative_to(p.repo)}\nnext: write analysis.md from it, then the plan")
            return 0
        print(cycles.render_status(c, where, today))
        return 0
    except (cycles.CycleError, drift.DriftConfigError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="foreman", description="foreman: risk-gated delivery of roadmap PRs by agents.")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--repo", help="project root (default: $FOREMAN_REPO or the nearest foreman.yaml upwards)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="show all PRs")
    sub.add_parser("next", help="show the next ready PR")
    s = sub.add_parser("show", help="show spec + metadata of a PR")
    s.add_argument("pr")
    r = sub.add_parser("run", help="run one PR (or the next ready ones)")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--pr")
    g.add_argument("--prs", nargs="+", metavar="PR", help="run an explicit sequence of PRs one by one")
    g.add_argument("--next", action="store_true")
    r.add_argument("--max", type=int, default=1, help="with --next: continue while PRs auto-merge")
    r.add_argument("--auto-approve", choices=["green", "yellow", "reviewed"], default=None,
                   help="local mode: auto-merge PRs up to this risk tier if gates pass and reviewer approves; "
                        "'reviewed' = any tier when the review is complete, all reviewers approve without "
                        "blocker/major and no hard override applies (decision 0014)")
    r.add_argument("--push", action="store_true", help="GitHub mode: push + open PR")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--force", action="store_true", help="ignore dependencies / in-flight check")
    r.add_argument("--revise", action="store_true",
                   help="improve the existing PR branch using failing checks + reviewer concerns")
    r.add_argument("--note", help="extra instructions for the implementer (highest priority)")
    r.add_argument("--recheck", action="store_true",
                   help="re-run gates + review on the existing branch without the implementer "
                        "(after a manual commit on the branch)")
    r.add_argument("--no-refresh", action="store_true",
                   help="skip the spec refresh: give the implementer the spec exactly as written")
    a = sub.add_parser("approve", help="local mode: squash-merge the PR branch into base")
    a.add_argument("pr")
    j = sub.add_parser("reject", help="drop the PR branch and worktree")
    j.add_argument("pr")
    w = sub.add_parser("sweep", help="GitHub mode: merge yellow PRs past the window")
    w.add_argument("--dry-run", action="store_true")
    d = sub.add_parser("docs", help="regenerate the status blocks in docs/ from git (--check for CI)")
    d.add_argument("--check", action="store_true", help="do not write; exit 1 if the docs are out of date")
    d.add_argument("--ref", default="HEAD", help="ref whose history defines what is merged (default: HEAD)")
    cy = sub.add_parser("cycle", help="improvement cycles: status / new / analyze / approve / amend / close")
    cy.add_argument("action", choices=["status", "new", "analyze", "approve", "amend", "close"])
    cy.add_argument("id", nargs="?", help="cycle id, e.g. 2026-12-C2 (default: the approved one, else the newest draft)")
    cy.add_argument("--add", nargs="+", metavar="PR", help="amend: PRs to add")
    cy.add_argument("--remove", nargs="+", metavar="PR", help="amend: PRs to remove")
    cy.add_argument("--goal", help="amend: goal of the added PRs (G1, G2, …)")
    cy.add_argument("--reason", help="amend: why the plan changes (required)")
    sp = sub.add_parser("spec", help="spec check (F-12): sections, acceptance criteria, critic")
    sp.add_argument("action", choices=["check"])
    sp.add_argument("pr")
    sp.add_argument("--no-critic", action="store_true", help="mechanical checks only (no agent)")
    f = sub.add_parser("drift", help="read-only: differences between the desired and the actual state")
    f.add_argument("--json", action="store_true", help="machine-readable output (for agents)")
    f.add_argument("--all", action="store_true", help="also show accepted findings and details of info findings")
    sub.add_parser("stats", help="calibration: bot risk tier vs your decisions, reviewer approval rate, cost")
    c = sub.add_parser("check-reviewer", help="run the reviewer model(s) on a canary PR with a planted bug")
    c.add_argument("--model", help="check only this model (default: reviewer.model and reviewer.second_model)")
    return ap


COMMANDS = {
    "status": cmd_status, "next": cmd_next, "show": cmd_show, "run": cmd_run,
    "approve": cmd_approve, "reject": cmd_reject, "sweep": cmd_sweep,
    "check-reviewer": cmd_check_reviewer, "stats": cmd_stats, "docs": cmd_docs, "drift": cmd_drift,
    "cycle": cmd_cycle, "spec": cmd_spec,
}


# commands that change branches, worktrees or state.json: one at a time per repository
LOCKED_COMMANDS = {"run", "approve", "reject", "sweep"}
# long commands: the Mac is kept awake while they run (F-09)
AWAKE_COMMANDS = {"run", "sweep"}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    try:
        repo = REPO_ROOT or find_repo(args.repo)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    why = production_checkout(repo)
    if why:
        print(f"error: {repo} is the production checkout ({why}). foreman runs only in the development checkout"
              " of a project.", file=sys.stderr)
        return 2
    try:
        p = _setup(repo)
        if args.cmd in LOCKED_COMMANDS:
            with run_lock(p.policy.work_dir), keep_awake(args.cmd in AWAKE_COMMANDS) as awake:
                if awake:
                    logging.getLogger("foreman").info("keeping the Mac awake while foreman runs (%s)", awake)
                for pr_id in p.state.mark_interrupted():
                    logging.getLogger("foreman").warning(
                        "%s was interrupted in an earlier run (status: interrupted). "
                        "Continue with `run --pr %s --revise` or start over with `reject %s`.", pr_id, pr_id, pr_id)
                return COMMANDS[args.cmd](p, args)
        return COMMANDS[args.cmd](p, args)
    except (BacklogError, gitops.GitError, github.GitHubError, cycles.CycleError, AlreadyRunning) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


__all__ = ["main", "EMOJI"]
