"""The per-PR delivery pipeline: worktree -> baseline -> implement -> gates -> review -> score -> merge/hand-off."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from foreman import (acceptance, agents, docs_rules, docs_status, gates, github, gitops, integrity, proof,
                     spec_refresh, speccheck)
from foreman.backlog import Backlog, RoadmapPR, extract_spec
from foreman.config import Gate, Policy
from foreman.diffstat import DiffReport, analyze, parse_numstat
from foreman.risk import BLOCKED, GREEN, RED, YELLOW, ReviewVerdict, RiskResult, score
from foreman.proc import fmt_duration
from foreman.state import State

log = logging.getLogger("foreman")


@dataclass
class Outcome:
    pr_id: str
    status: str  # merged | awaiting_approval | pr_open | failed | blocked | planned | rejected
    risk: RiskResult | None = None
    message: str = ""


@dataclass
class Tokens:
    by_role: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, role: str, usage: dict[str, int] | None) -> None:
        if not usage:
            return
        slot = self.by_role.setdefault(role, {})
        for k, v in usage.items():
            if isinstance(v, int):
                slot[k] = slot.get(k, 0) + v

    def lines(self) -> list[str]:
        out = []
        for role, u in self.by_role.items():
            out.append(
                f"- {role}: total {u.get('total_tokens', 0):,} "
                f"(in {u.get('input_tokens', 0):,}, out {u.get('output_tokens', 0):,}, "
                f"thinking {u.get('thinking_tokens', 0):,}, cache read {u.get('cache_read_tokens', 0):,})"
            )
        return out or ["- not reported by agy"]


class Pipeline:
    def __init__(self, policy: Policy, backlog: Backlog, state: State):
        self.policy = policy
        self.backlog = backlog
        self.state = state
        self.repo = policy.repo_root
        self.actual_model: str | None = None
        self.last_results: dict[str, gates.GateResult] = {}  # gate results of the last check() run
        self.last_proof: proof.Proof | None = None  # F-10: the changed tests on the base commit
        self.last_spec_check: speccheck.SpecCheck | None = None  # F-12: the spec before any work
        self.last_acceptance: list[acceptance.Coverage] = []    # F-12: criteria proven by tests failing on base

    # ------------------------------------------------------------- helpers
    def merged(self) -> dict[str, datetime]:
        return gitops.merged_prs(self.repo, self.policy.base_branch)

    def released(self) -> dict[str, datetime] | None:
        """Release dates for soak timing, or None when soak counts from merge (policy soak_from)."""
        if self.policy.soak_from != "release":
            return None
        return gitops.released_prs(self.repo, self.policy.base_branch, self.policy.release_tag_pattern)

    def worktree_path(self, pr: RoadmapPR) -> Path:
        return self.policy.worktrees_dir / pr.id

    def spec(self, pr: RoadmapPR) -> str:
        md = self.policy.roadmap_md.read_text(encoding="utf-8")
        text = extract_spec(md, pr.spec_id)
        if pr.spec_id != pr.id:
            text = (
                f"NOTE: this is follow-up {pr.id} ('{pr.title}'). Implement ONLY the second step "
                f"described below for {pr.spec_id} (switching the default to the new behaviour).\n\n" + text
            )
        return text

    @staticmethod
    def verify_gates(pr: RoadmapPR) -> list[Gate]:
        return [Gate(name=f"verify-{i}", cmd=cmd, timeout=900) for i, cmd in enumerate(pr.verify, 1)]

    def commit_message(self, pr: RoadmapPR, risk: RiskResult, summary: str = "") -> str:
        body = f"{pr.id}: {pr.title} ({', '.join(pr.closes)})"
        if summary:
            body += f"\n\n{summary.strip()[:2000]}"
        return f"{body}\n\n{gitops.trailer('PR')}: {pr.id}\n{gitops.trailer('Risk')}: {risk.tier} ({risk.score})\n"

    # ------------------------------------------------------------- docs
    DOCS_TRAILER = "Docs"

    def _is_docs_commit(self, cwd: Path, ref: str = "HEAD") -> bool:
        msg = gitops.git("log", "-1", "--format=%B", ref, cwd=cwd, check=False)
        return f"{gitops.trailer(self.DOCS_TRAILER)}:" in msg

    def drop_docs_commit(self, wt: Path) -> bool:
        """Remove foreman's own docs commit from the branch tip (before a revision re-checks the diff)."""
        if self._is_docs_commit(wt):
            gitops.reset_hard(wt, "HEAD~1")
            return True
        return False

    def work_message(self, pr: RoadmapPR) -> str:
        """Commit message of the PR's work commit (skipping foreman's docs commit at the tip)."""
        ref = f"{pr.branch}~1" if self._is_docs_commit(self.repo, pr.branch) else pr.branch
        return gitops.git("log", "-1", "--format=%B", ref, cwd=self.repo)

    def write_docs(self, pr: RoadmapPR, wt: Path, approved: str | None) -> bool:
        """Status blocks + docs/changes/<PR>.md as one commit on the PR branch, written as if merged.

        Status depends only on which PRs are merged, and the branch already carries this PR's trailer, so the
        result is exact after the squash/GitHub merge. Never blocks a merge: on error it logs and rolls back.
        """
        if not (self.policy.docs or {}):
            return False
        self.drop_docs_commit(wt)
        st = self.state.get(pr.id)
        base = st.get("base") or gitops.git("merge-base", self.policy.base_branch, "HEAD", cwd=wt)
        try:
            notes = docs_status.changes_dir(self.policy, wt)
            if notes is not None:
                files = [(f.path, f.added, f.deleted)
                         for f in parse_numstat(gitops.numstat(wt, base, include_worktree=False))]
                added = gitops.git("diff", "--diff-filter=A", "--name-only", f"{base}..HEAD", cwd=wt).split()
                risk = f"{st['risk']} ({st['score']})" if st.get("risk") else None
                notes.mkdir(parents=True, exist_ok=True)
                (notes / f"{pr.id}.md").write_text(docs_status.change_note(
                    pr, risk=risk, approved=approved, summary=st.get("review_summary", ""),
                    implementer_summary=st.get("implementer_summary", ""),
                    concerns=st.get("review_concerns") or [], files=files, added=added,
                    spec_refresh=st.get("spec_refresh") or None,
                ), encoding="utf-8")
            docs_status.sync(self.policy, self.backlog, ref="HEAD", root=wt)
            committed = gitops.commit_all(
                wt, f"docs: status and change note for {pr.id}\n\n{gitops.trailer(self.DOCS_TRAILER)}: {pr.id}\n")
        except Exception as e:  # docs must never block delivery; CI `foreman docs --check` will flag drift
            log.warning("[%s] docs not updated: %s", pr.id, e)
            gitops.reset_hard(wt, "HEAD")
            return False
        if committed:
            log.info("[%s] 📝 docs: status blocks + change note committed on the branch", pr.id)
        return committed

    # ------------------------------------------------------------- spec refresh
    def refresh_spec(self, pr: RoadmapPR, spec: str, wt: Path, logs: Path, tokens: "Tokens",
                     revise: bool = False) -> tuple[str, spec_refresh.SpecRefresh | None]:
        """Spec for this run: the roadmap section, refreshed against the current code when configured."""
        s = self.policy.spec_refresh
        if s is None:
            return spec, None
        source = spec_refresh.digest(spec)
        prior = self.state.get(pr.id).get("spec_refresh") or {}
        if revise and prior.get("source_sha") == source and prior.get("status") != "unavailable":
            r = spec_refresh.SpecRefresh.from_state(prior)
            log.info("[%s] 📐 spec refresh: reusing the previous result (%s)", pr.id, r.status)
            return r.effective(spec), r
        tracked = gitops.git("ls-files", cwd=wt).splitlines()
        context = spec_refresh.build_context(spec, wt, tracked, s.max_context_chars)
        notes = spec_refresh.dependency_notes(self.policy, pr, wt)
        log.info("[%s] 📐 spec refresh (model: %s, context %d chars) …", pr.id, s.model or "agy default", len(context))
        r, usage = agents.run_spec_refresh(pr, spec, context, notes, self.policy, wt, logs / "spec-refresh.log")
        tokens.add("spec-refresh", usage)
        if r.status == "updated":
            problems = spec_refresh.validate(spec, r.spec)
            if problems:
                log.warning("[%s] 📐 refreshed spec discarded: %s", pr.id, "; ".join(problems))
                r = spec_refresh.SpecRefresh("rejected", "", r.changes + [f"discarded by foreman: {p}" for p in problems],
                                             r.questions)
        self.state.update(pr.id, spec_refresh=r.to_state(source))
        self.policy.reports_dir.mkdir(parents=True, exist_ok=True)
        if r.status == "updated":
            (self.policy.reports_dir / f"{pr.id}-spec.md").write_text(r.effective(spec) + "\n", encoding="utf-8")
        icon = {"current": "✔", "updated": "✎", "obsolete": "⚠", "rejected": "✘", "unavailable": "–"}.get(r.status, "?")
        (log.warning if r.status == "unavailable" else log.info)("[%s] 📐 spec %s %s%s", pr.id, icon, r.status,
                 "" if not r.changes else " — " + "; ".join(r.changes)[:300])
        for q in r.questions:
            log.info("[%s]    ? %s", pr.id, q[:240])
        return r.effective(spec), r

    def baseline(self, base_sha: str, fresh: bool = False) -> dict[str, gates.GateResult]:
        """Gate results on the untouched base commit, in a throwaway detached worktree (cached)."""
        cached = None if fresh else gates.load_baseline(self.policy, base_sha)
        if cached is not None:
            return cached
        path = self.policy.worktrees_dir / f"_baseline-{base_sha[:8]}"
        log.info("baseline gates on %s …", base_sha[:8])
        gitops.add_detached_worktree(self.repo, path, base_sha)
        try:
            results = gates.run_all(self.policy.gates, path, self.policy.reports_dir / f"baseline-{base_sha[:8]}",
                                    label=f"baseline {base_sha[:8]}")
        finally:
            gitops.remove_worktree(self.repo, path)
        if not gates.not_run(results):  # a gate that could not run is not a baseline: never cache it
            gates.save_baseline(self.policy, base_sha, results)
        return results

    def docs_violations(self, pr: RoadmapPR, wt: Path, base_sha: str) -> list[docs_rules.Violation]:
        """Living-docs rules (foreman.yaml docs.rules) on the worktree vs base, uncommitted changes included."""
        if not docs_rules.rules(self.policy):
            return []
        gitops.git("add", "-A", "--intent-to-add", ".", cwd=wt, check=False)
        diff = gitops.git("diff", base_sha, cwd=wt, check=False)
        status = gitops.git("diff", "--name-status", base_sha, cwd=wt, check=False)
        return docs_rules.check(self.policy, diff, status, exempt=pr.docs_exempt)

    def check(self, pr: RoadmapPR, wt: Path, baseline: dict, log_dir: Path,
              base_sha: str | None = None) -> list[gates.Regression]:
        current = gates.run_all(self.policy.gates, wt, log_dir, label=pr.id)
        self.last_results = current
        regs = gates.regressions(current, baseline)
        if pr.verify:
            log.info("[%s]  PR-specific verification (%d):", pr.id, len(pr.verify))
        verify = gates.run_all(self.verify_gates(pr), wt, log_dir, label=pr.id)
        regs += gates.must_pass(verify)
        hidden = integrity.ignored_new_files(gitops.ignored_untracked(wt))
        if hidden:
            regs.append(gates.Regression(
                "git-ignored-files",
                f"{len(hidden)} path(s) exist in the worktree but are git-ignored, so they will NOT be committed; "
                "checks may pass here and fail on a clean checkout",
                "\n".join(hidden[:30]) + "\nRename or move them so .gitignore no longer matches "
                "(do not edit .gitignore), or delete them if they are not needed."))
        base_sha = base_sha or gitops.git("merge-base", self.policy.base_branch, "HEAD", cwd=wt)
        missing_docs = self.docs_violations(pr, wt, base_sha)
        if missing_docs:
            regs.append(gates.Regression(
                "docs", f"{len(missing_docs)} documentation rule(s) violated: the docs no longer match the change",
                "\n".join(v.text() for v in missing_docs)
                + "\nUpdate the named file(s) in this PR: only the parts your change made outdated."))
        if regs:
            log.warning("[%s] ✘ %d check(s) failing vs baseline:", pr.id, len(regs))
            for r in regs:
                first = " | ".join(l.strip() for l in r.details.splitlines()[-3:] if l.strip())[:300]
                log.warning("[%s]    - %s: %s%s", pr.id, r.gate, r.reason, f" — {first}" if first else "")
        else:
            log.info("[%s] ✔ all checks pass (no new failures vs baseline)", pr.id)
        return regs

    def suite_findings(self, wt: Path, base_sha: str, baseline: dict) -> list[str]:
        """Signs that the test suite was weakened: removed tests/asserts, new skips, fewer collected tests."""
        found = integrity.scan_test_diff(gitops.diff_text(wt, base_sha), self.policy.test_paths)
        return found + gates.count_findings(self.last_results, baseline)

    def review_checks(self, pr: RoadmapPR, findings: list[str] | None = None) -> str:
        lines = [f"- gate `{g.name}`: no new failures vs base (`{g.cmd}`)" for g in self.policy.gates]
        lines += [f"- PR verification `{c}`: exit 0" for c in pr.verify]
        if docs_rules.rules(self.policy):
            lines.append("- documentation rules (" + ", ".join(r.name for r in docs_rules.rules(self.policy))
                         + "): satisfied")
        if self.last_acceptance:
            lines.append(f"- {acceptance.summary(self.last_acceptance)} (run by the orchestrator):")
            lines += [f"  - criterion {c.index}: {c.status} — {c.detail}" for c in self.last_acceptance]
        if self.last_proof is not None and self.last_proof.status != proof.SKIPPED:
            lines.append(f"- {self.last_proof.line()} (run by the orchestrator: the PR's test files on the base commit)")
        if findings:
            lines.append("- INTEGRITY WARNINGS (tests weakened / possible secrets; check whether each is justified):")
            lines += [f"  - {f}" for f in findings]
        lines.append("Passing checks only prove what they test; judge the tests themselves too.")
        return "\n".join(lines)

    def second_opinion_reasons(self, diff: DiffReport, static: RiskResult, first: ReviewVerdict) -> list[str]:
        s = self.policy.reviewer
        if not s.second_model or s.second_model == s.model:
            return []
        when, why = set(s.second_when), []
        if "sensitive" in when and diff.sensitive:
            why.append("sensitive paths")
        if "static_red" in when and static.tier == RED:
            why.append("static risk is red")
        if "truncated" in when and first.available and not first.complete:
            why.append("first review incomplete")
        if "disagreement" in when and first.available and first.inconsistent:
            why.append("first reviewer contradicted itself")
        if not first.available:
            why.append("first reviewer unavailable")
        return why

    def review(
        self, pr: RoadmapPR, spec: str, wt: Path, base_sha: str, diff: DiffReport, static: RiskResult,
        logs: Path, tokens: "Tokens", findings: list[str] | None = None,
        previous: str = "", revision_files: list[str] | None = None,
    ) -> ReviewVerdict:
        from foreman.diffstat import _match

        s = self.policy.reviewer
        parts, dropped = agents.review_chunks(gitops.diff_text(wt, base_sha), self.policy)
        # tests are already in the diff in full; spend the context budget on production code
        skip = lambda p: _match(p, self.policy.forbidden_paths + self.policy.test_paths)  # noqa: E731
        context = agents.build_review_context(wt, base_sha, s.max_context_chars, skip=skip)
        checks = self.review_checks(pr, findings)

        size = sum(len(p) for p in parts)
        log.info("[%s] reviewer (model: %s, diff %d chars%s, context %d chars) …",
                 pr.id, s.model or "agy default", size,
                 f" in {len(parts)} parts, each reviewed in full" if len(parts) > 1 else "", len(context))

        def review_all(model: str | None, log_name: str, role: str) -> ReviewVerdict:
            extra = {"previous": previous} if previous else {}

            def one(i: int, part: str):
                if len(parts) > 1:
                    log.info("[%s] review part %d/%d (%d chars) …", pr.id, i, len(parts), len(part))
                log_file = logs / (f"{log_name}.log" if len(parts) == 1 else f"{log_name}-part{i}.log")
                return agents.run_reviewer(pr, spec, part, self.policy, wt, log_file,
                                           context=context, checks=checks, model=model, **extra)

            workers = max(1, min(s.parallel_parts or 1, len(parts)))
            if workers == 1:
                results = [one(i, part) for i, part in enumerate(parts, 1)]
            else:  # F-09: parts are independent agy processes; results are kept in part order
                log.info("[%s] reviewing %d parts, %d at a time", pr.id, len(parts), workers)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(one, i, part) for i, part in enumerate(parts, 1)]
                    results = [f.result() for f in futures]
            verdicts = []
            for v, usage in results:
                tokens.add(role, usage)
                verdicts.append(v)
            merged = verdicts[0] if len(verdicts) == 1 else agents.merge_verdicts(verdicts)
            if len(verdicts) > 1:
                merged.reviewers = list(dict.fromkeys(merged.reviewers))
            if dropped and merged.available:
                merged.complete = False
                merged.incomplete_reasons.append(dropped)
            return merged

        first = review_all(None, "reviewer", "reviewer")
        self._log_review(pr, first)
        verdicts = [first]

        why = self.second_opinion_reasons(diff, static, first)
        if why:
            log.info("[%s] second reviewer (model: %s) because: %s", pr.id, s.second_model, ", ".join(why))
            second = review_all(s.second_model, "reviewer-second", "reviewer-second")
            self._log_review(pr, second)
            verdicts.append(second)
        merged = agents.merge_verdicts(verdicts)
        if revision_files:
            limited = agents.limit_to_revision(merged, revision_files)
            if limited.approve != merged.approve or limited.count("major") != merged.count("major"):
                log.info("[%s] F-09: %d new major concern(s) outside the files this revision changed -> minor",
                         pr.id, merged.count("major") - limited.count("major"))
            merged = limited
        return merged

    @staticmethod
    def _log_review(pr: RoadmapPR, v: ReviewVerdict) -> None:
        who = ", ".join(v.reviewers)
        if not v.available:
            log.warning("[%s] 🔎 %s unavailable: %s", pr.id, who, "; ".join(v.concerns)[:200])
            return
        log.info("[%s] 🔎 %s: %s — %s", pr.id, who, "approve" if v.approve else "changes requested", v.summary[:200])
        for i in v.issues:
            log.info("[%s]    - %s", pr.id, i.text()[:240])
        if not v.complete:
            log.warning("[%s]    review incomplete: %s", pr.id, "; ".join(v.incomplete_reasons))

    def write_report(
        self,
        pr: RoadmapPR,
        risk: RiskResult,
        diff: DiffReport | None,
        review: ReviewVerdict | None,
        attempts: int,
        regressions: list[gates.Regression],
        tokens: Tokens,
    ) -> Path:
        lines = [
            f"# {pr.id}: {pr.title}",
            "",
            f"**Risk:** {risk.label()}  ",
            f"**Closes:** {', '.join(pr.closes)}  ",
            f"**Attempts:** {attempts}  ",
            f"**Implementer model:** {self.actual_model or self.policy.implementer.model or 'agy default'}  ",
            f"**Reviewer model(s):** {', '.join(review.reviewers) if review and review.reviewers else (self.policy.reviewer.model or 'agy default')}  ",
            f"**Generated:** {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}",
            "",
            "## Risk breakdown",
            *[f"- {r}" for r in risk.reasons],
            "",
            "## Tokens",
            *tokens.lines(),
        ]
        if diff is not None:
            lines += ["", f"## Diff ({diff.changed_lines} lines, weighted {diff.weighted_lines:.0f}, "
                          f"{len(diff.files)} files)"]
            lines += [f"- `{f.path}` +{f.added} −{f.deleted}" for f in diff.files]
        if review is not None:
            status = "unavailable" if not review.available else ("approve" if review.approve else "changes requested")
            if review.available and not review.complete:
                status += " (incomplete)"
            lines += ["", f"## Reviewer: {status}", review.summary]
            if review.available:
                lines += [f"- {i.text()}" for i in review.issues] or ["- no concerns"]
                if review.incomplete_reasons:
                    lines += [f"- ⚠ incomplete: {r}" for r in review.incomplete_reasons]
                if review.checklist:
                    lines += ["", "### Review checklist"]
                    lines += [f"- {'✔' if (v or {}).get('ok') else '✘'} **{k}**: {(v or {}).get('evidence', '')}"
                              for k, v in review.checklist.items()]
            else:
                lines += [f"- {c}" for c in review.concerns]
        sr = self.state.get(pr.id).get("spec_refresh") or {}
        if sr:
            lines += ["", f"## Spec refresh: {sr.get('status')}"]
            lines += [f"- {c}" for c in sr.get("changes") or []] or ["- no changes"]
            lines += [f"- ❓ {q}" for q in sr.get("questions") or []]
            if sr.get("status") == "updated":
                lines.append(f"- refreshed spec: `{self.policy.reports_dir / (pr.id + '-spec.md')}`")
        if pr.verify:
            lines += ["", "## PR-specific verification", *[f"- `{c}`" for c in pr.verify]]
        sc = self.last_spec_check
        if sc is not None:
            lines += ["", f"## Spec check: {sc.count('error')} error(s), {sc.count('warn')} warning(s) "
                          f"· critic: {sc.critic}"]
            if sc.summary:
                lines.append(sc.summary)
            lines += [f"- {i.text()}" + (f" (quote: “{i.quote[:160]}”)" if i.quote else "")
                      for i in sc.issues] or ["- no issues"]
        if self.last_acceptance:
            lines += ["", f"## Acceptance: {acceptance.summary(self.last_acceptance)}"]
            icon = {acceptance.PROVEN: "✔", acceptance.NOT_PROVEN: "✘", acceptance.MISSING: "✘",
                    acceptance.UNTESTED: "?"}
            lines += [f"- {icon[c.status]} {c.index}. {c.text[:200]} — **{c.status}**: {c.detail}"
                      for c in self.last_acceptance]
        pf = self.last_proof
        if pf is not None:
            lines += ["", f"## Tests vs base: {pf.status}", f"- {pf.line()}"]
            lines += [f"- module: `{m}`" for m in pf.modules[:10]]
            lines += [f"- fails on base: `{t}`" for t in pf.failing[:10]]
            if len(pf.failing) > 10:
                lines.append(f"- … {len(pf.failing) - 10} more")
        if regressions:
            lines += ["", "## Failing checks"]
            lines += [f"- **{r.gate}**: {r.reason}" for r in regressions]
        lines += ["", "---", "_Generated by foreman. See docs/HOW_IT_WORKS.md in the foreman repository._"]
        self.policy.reports_dir.mkdir(parents=True, exist_ok=True)
        path = self.policy.reports_dir / f"{pr.id}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    @staticmethod
    def _format_feedback(regs: list[gates.Regression], concerns: list[str], note: str | None) -> str:
        parts = []
        if note:
            parts.append(f"## Notes from the human reviewer (highest priority)\n{note}")
        if concerns:
            parts.append("## Reviewer concerns on the previous version\n" + "\n".join(f"- {c}" for c in concerns))
        if regs:
            parts.append("## Failing checks\n" + "\n\n".join(f"[{r.gate}] {r.reason}\n{r.details}" for r in regs))
        return "\n\n".join(parts)

    # ---------------------------------------------------------------- run
    def run(
        self,
        pr: RoadmapPR,
        push: bool = False,
        dry_run: bool = False,
        force: bool = False,
        revise: bool = False,
        note: str | None = None,
        auto_approve: str | None = None,
        no_refresh: bool = False,
        recheck: bool = False,
    ) -> Outcome:
        """``recheck``: re-run the gates and the review on the existing branch without the implementer, e.g. after
        a manual commit on the branch (approve refuses a branch that changed after its checks)."""
        if recheck:
            revise = True
        merged = self.merged()
        if pr.id in merged:
            return Outcome(pr.id, "merged", message="already merged")
        blockers = self.backlog.blockers(pr, merged, released=self.released())
        if blockers and not force:
            return Outcome(pr.id, "blocked", message="; ".join(blockers))
        others = [p for p in self.state.in_flight(set(merged)) if p != pr.id]
        if others and not force:
            return Outcome(pr.id, "blocked", message=f"another PR is in flight: {', '.join(others)}")
        has_branch = gitops.branch_exists(self.repo, pr.branch)
        if has_branch and not revise:
            return Outcome(pr.id, "blocked", message=f"branch {pr.branch} exists: use --revise to improve it, "
                                                     f"or `reject {pr.id}` to start over")
        if revise and not has_branch:
            return Outcome(pr.id, "blocked", message="nothing to revise: no branch yet")
        revisions = int(self.state.get(pr.id).get("revisions", 0) or 0)
        max_rev = self.policy.reviewer.max_revisions
        if revise and not recheck and max_rev and revisions >= max_rev and not force:
            return Outcome(pr.id, "blocked", message=(
                f"{pr.id} already had {revisions} revision(s) (reviewer.max_revisions={max_rev}). Each round reviews "
                f"more code and finds new concerns; decide instead: approve it, split the rest into a follow-up PR, "
                f"or reject it and re-specify. To revise anyway: run --pr {pr.id} --revise --force"))

        spec = self.spec(pr)
        static = score(pr, self.policy)
        if dry_run:
            return Outcome(pr.id, "planned", static,
                           f"branch {pr.branch}; spec {len(spec)} chars; verify {len(pr.verify)} cmd(s); "
                           f"static risk {static.label()}")

        base_sha = gitops.rev_parse(self.repo, self.policy.base_branch)
        wt = self.worktree_path(pr)
        logs = self.policy.reports_dir / f"{pr.id}-logs"
        tokens = Tokens()

        # 0. F-12: is the spec good enough to hand over? (fresh runs only: a revision keeps its spec)
        if speccheck.enabled(self.policy) and not revise:
            sc, usage = speccheck.run(self.policy, pr, spec, self.repo, logs / "spec-check.log")
            tokens.add("spec-check", usage)
            self.last_spec_check = sc
            self.state.update(pr.id, spec_check=sc.as_dict())
            (log.warning if sc.errors else log.info)("[%s] %s", pr.id, sc.line())
            for i in sc.issues:
                if i.severity != speccheck.INFO:
                    log.info("[%s]    %s", pr.id, i.text())
            if speccheck.blocking(self.policy, sc) and not force:
                risk = RiskResult(0, RED, ["spec check: " + i.problem for i in sc.errors])
                report = self.write_report(pr, risk, None, None, 0, [], tokens)
                return Outcome(pr.id, "blocked", risk,
                               "the spec is not ready (spec_check.mode=block):\n  "
                               + "\n  ".join(i.text() for i in sc.errors)
                               + f"\nreport: {report}\nfix the spec, or run again with --force")

        # 1. baseline on the untouched base commit (cached)
        baseline = self.baseline(base_sha)
        broken = gates.not_run(baseline)
        if broken:
            # the tool itself did not run on base (network, missing binary): once more, then stop with the reason,
            # because comparing against it would report every existing violation as new
            log.warning("[%s] gate(s) did not run on base: %s; once more …", pr.id, "; ".join(broken))
            baseline = self.baseline(base_sha, fresh=True)
            broken = gates.not_run(baseline)
            if broken:
                return Outcome(pr.id, "blocked", message=(
                    "gate(s) could not run on the base commit, so there is nothing to compare with:\n  "
                    + "\n  ".join(broken)
                    + "\nCheck the network and the tools (uvx, uv, pytest), then run again."))
        red = gates.red_base(baseline, self.policy.base_allowed_failures)
        if red and not force:
            # one fresh run before blaming main: a flaky test fails once, a real failure fails again
            log.warning("[%s] base %s is red (%s); running the base gates once more …",
                        pr.id, base_sha[:8], "; ".join(red))
            baseline = self.baseline(base_sha, fresh=True)
            red = gates.red_base(baseline, self.policy.base_allowed_failures)
        if red and not force:
            return Outcome(pr.id, "blocked", message=(
                f"base {self.policy.base_branch} ({base_sha[:8]}) is red, so new failures would hide behind old ones:\n  "
                + "\n  ".join(red)
                + "\nFix main first (a small Foreman-Manual commit), or list known failures in foreman.yaml "
                  "baseline.allowed_failures, or run with --force."))
        if red:
            log.warning("[%s] base is red (--force): %s", pr.id, "; ".join(red))

        # 2. worktree (new, or existing branch rebased onto the current base for --revise)
        gitops.add_worktree(self.repo, wt, pr.branch, base_sha)
        feedback: str | None = None
        if revise:
            if self.drop_docs_commit(wt):
                log.info("[%s] dropped the previous docs commit; it is rewritten at merge time", pr.id)
            if not gitops.is_clean(wt):
                gitops.commit_all(wt, f"{pr.id}: wip before revision")
            try:
                gitops.rebase(wt, base_sha)
            except gitops.GitError as e:
                return Outcome(pr.id, "failed", message=f"rebase onto {base_sha[:8]} failed: {e}")
            log.info("[%s] pre-check of existing branch …", pr.id)
            regs = self.check(pr, wt, baseline, logs / "precheck", base_sha)
            if recheck and regs:
                self.state.update(pr.id, status="failed", reason="gates (recheck)")
                risk = RiskResult(0, RED, ["recheck: gates fail on the branch"])
                report = self.write_report(pr, risk, None, None, 0, regs, tokens)
                return Outcome(pr.id, "failed", risk, f"gates fail on the branch; see {report}")
            prior = self.state.get(pr.id)
            feedback = None if recheck else (
                self._format_feedback(regs, prior.get("review_concerns", []), note) or None)
            if recheck:
                log.info("[%s] recheck: gates pass, skipping the implementer; review follows", pr.id)
            elif feedback is None:
                log.info("[%s] pre-check passes and there is no new feedback: skipping the implementer", pr.id)
        elif note:
            feedback = self._format_feedback([], [], note)
        self.state.update(pr.id, status="in_progress", branch=pr.branch, worktree=str(wt), base=base_sha)
        # F-09: what the previous review said, before this run overwrites it
        prior_concerns = list(self.state.get(pr.id).get("review_concerns") or []) if revise else []
        revision_start = gitops.rev_parse(wt, "HEAD") if revise else None

        # 2b. spec refresh: does the spec still match the code? (implementer and reviewer get the result)
        if not no_refresh:
            spec, refreshed = self.refresh_spec(pr, spec, wt, logs, tokens, revise=revise)
            if refreshed is not None and refreshed.status == "obsolete" and not force:
                if not revise:  # nothing was implemented: do not leave an empty branch behind
                    gitops.remove_worktree(self.repo, wt, pr.branch)
                self.state.update(pr.id, status="failed", reason="spec obsolete")
                risk = RiskResult(0, RED, ["spec refresh: the spec looks obsolete against the current code"])
                report = self.write_report(pr, risk, None, None, 0, [], tokens)
                why = "; ".join(refreshed.changes) or "no reason given"
                return Outcome(pr.id, "blocked", risk,
                               f"spec looks obsolete: {why}\nreport: {report}\nfix the spec in the roadmap, or run "
                               f"again with --no-refresh (use the spec as written) or --force")

        # 3. implement + gates, with feedback loop
        max_attempts = self.policy.implementer.max_attempts
        regs: list[gates.Regression] = []
        attempt = 0
        skip_implementer = revise and feedback is None
        implementer_summary = self.state.get(pr.id).get("implementer_summary", "") if revise else ""
        for attempt in range(1, max_attempts + 1):
            if skip_implementer:
                break
            log.info("[%s] implementer attempt %d/%d (model: %s, effort: %s)%s …", pr.id, attempt, max_attempts,
                     self.policy.implementer.model or "agy default", self.policy.implementer.effort or "default",
                     " [revision]" if revise else "")
            res, usage, stream = agents.run_implementer(pr, spec, self.policy, wt,
                                                        logs / f"implementer-{attempt}.log", feedback, revision=revise)
            tokens.add("implementer", usage)
            self.actual_model = stream.model or self.actual_model
            implementer_summary = (stream.response or implementer_summary or "").strip()
            u = usage or {}
            log.info("[%s] 🏁 implementer done in %s · %d tool calls · status %s · tokens %s",
                     pr.id, fmt_duration(res.duration), stream.tool_calls, stream.status or ("timeout" if res.timed_out else res.returncode),
                     f"{u.get('total_tokens', 0):,}" if u else "n/a")
            if stream.unavailable:
                # agy refused before doing anything (unknown model, auth, quota): another attempt cannot help
                if not revise:
                    gitops.remove_worktree(self.repo, wt, pr.branch)
                self.state.update(pr.id, status="failed", reason="agent unavailable", attempts=attempt)
                why = stream.error or "agy returned ERROR without doing anything"
                risk = RiskResult(0, RED, [f"implementer unavailable: {why}"])
                report = self.write_report(pr, risk, None, None, attempt, [], tokens)
                return Outcome(pr.id, "failed", risk,
                               f"the implementer agent could not start (agy): {why}\n"
                               f"Nothing was changed{'' if revise else ' and the branch was removed'}. Check agy "
                               f"(`agy models`, `agy usage`, the model names in foreman.yaml), then run again.\n"
                               f"report: {report}")
            if res.timed_out:
                feedback = "The previous attempt timed out. Make a smaller, focused change."
                regs = [gates.Regression("implementer", "timed out")]
                continue
            if not parse_numstat(gitops.numstat(wt, base_sha)):
                feedback = "The previous attempt changed no files. Implement the specification."
                regs = [gates.Regression("implementer", "no changes")]
                continue
            log.info("[%s] running gates …", pr.id)
            regs = self.check(pr, wt, baseline, logs / f"gates-{attempt}", base_sha)
            if not regs:
                break
            feedback = self._format_feedback(regs, [], note)
        else:
            self.state.update(pr.id, status="failed", attempts=attempt, reason="gates")
            risk = RiskResult(0, RED, ["gates failed after max attempts"])
            report = self.write_report(pr, risk, None, None, attempt, regs, tokens)
            return Outcome(pr.id, "failed", risk, f"gates failed after {attempt} attempts; see {report}")

        # 4. forbidden-path check, commit
        implemented = revise and not skip_implementer
        diff = analyze(parse_numstat(gitops.numstat(wt, base_sha)), self.policy)
        if diff.forbidden:
            risk = score(pr, self.policy, diff)
            report = self.write_report(pr, risk, diff, None, attempt, [], tokens)
            self.state.update(pr.id, status="failed", reason="forbidden paths", attempts=attempt)
            return Outcome(pr.id, "blocked", risk, f"forbidden paths touched; see {report}")
        prelim = score(pr, self.policy, diff, attempts=attempt)
        gitops.commit_all(wt, self.commit_message(pr, prelim))
        revision_files: list[str] = []
        if implemented and revision_start:
            revision_files = [f for f in gitops.git("diff", "--name-only", revision_start, "HEAD",
                                                    cwd=wt).splitlines() if f]
            revisions += 1
            self.state.update(pr.id, revisions=revisions)
        previous = agents.previous_review_section(revisions if revise else 0, prior_concerns, note, revision_files)
        findings = self.suite_findings(wt, base_sha, baseline)
        findings += integrity.golden_regenerated(sorted(logs.glob("implementer-*.log")))
        secrets = integrity.scan_secrets(gitops.diff_text(wt, base_sha), self.policy.reviewer.summarize_paths)
        for f in findings:
            log.warning("[%s] ⚠ tests: %s", pr.id, f)
        for f in secrets:
            log.warning("[%s] ⚠ secrets: %s", pr.id, f)
        # F-10: do the changed tests fail without the change?
        self.last_proof = proof.run(self.policy, self.repo, wt, base_sha, pr, logs)
        (log.warning if self.last_proof.status == proof.PROVES_NOTHING else log.info)(
            "[%s] %s", pr.id, self.last_proof.line())
        criteria = acceptance.parse(spec)
        self.last_acceptance = acceptance.coverage(criteria, wt, self.last_proof) if criteria else []
        unproven = sum(1 for c in self.last_acceptance if c.status != acceptance.PROVEN)
        if self.last_acceptance:
            (log.warning if unproven else log.info)("[%s] %s", pr.id, acceptance.summary(self.last_acceptance))

        # 5. independent review (+ second opinion on risky PRs)
        # second-opinion triggers ("static_red") see the score before review, golden/size/sensitive included
        review = self.review(pr, spec, wt, base_sha, diff, prelim, logs, tokens,
                             findings + [f"possible secret: {x}" for x in secrets],
                             previous=previous, revision_files=revision_files)

        # 6. final score; amend commit with the final risk trailer
        risk = score(pr, self.policy, diff, review, attempts=attempt, test_findings=findings,
                     secret_findings=secrets,
                     tests_prove_nothing=self.last_proof.status == proof.PROVES_NOTHING,
                     acceptance_unproven=unproven, acceptance_total=len(self.last_acceptance))
        gitops.git("commit", "--amend", "-q", "-m", self.commit_message(pr, risk, review.summary), cwd=wt)
        # approve merges exactly this commit: anything committed on the branch later was not checked (F-08)
        self.state.update(pr.id, checked_sha=gitops.rev_parse(wt, "HEAD"))
        report = self.write_report(pr, risk, diff, review, attempt, [], tokens)
        self.state.update(pr.id, attempts=attempt, risk=risk.tier, score=risk.score, report=str(report),
                          review_concerns=review.concerns, tokens=tokens.by_role, base=base_sha,
                          review_summary=review.summary, implementer_summary=implementer_summary[:4000],
                          reviewer_approved=bool(review.available and review.approve),
                          test_findings=findings, secret_findings=secrets, proof=self.last_proof.as_dict(),
                          acceptance=acceptance.as_dicts(self.last_acceptance))

        # 7. hand-off
        return self._publish(pr, risk, review, report, push, auto_approve=auto_approve,
                             sensitive=bool(diff.sensitive))

    def _can_local_auto_merge(
        self, risk: RiskResult, review: ReviewVerdict | None, auto_approve: str | None, sensitive: bool = False
    ) -> bool:
        if not (review and review.available and review.approve and review.complete):
            return False
        if sensitive and not self.policy.merge.get("auto_merge_sensitive", False):
            return False
        if auto_approve == "reviewed":
            # Decision 0014: any tier merges when the review is complete, every reviewer approved without a
            # blocker/major concern, and nothing in risk.hard needs the owner. A red PR also needs a second
            # reviewer (it gets one: second_opinion_reasons sees the pre-review score).
            if risk.tier == BLOCKED or risk.hard or review.serious:
                return False
            if risk.tier == RED and len(set(review.reviewers)) < 2:
                return False
            return True
        if auto_approve == YELLOW:
            return risk.tier in (GREEN, YELLOW)
        if auto_approve == GREEN or self.policy.merge.get("local_auto_merge", False):
            return risk.tier == GREEN
        return False

    def _publish(
        self,
        pr: RoadmapPR,
        risk: RiskResult,
        review: ReviewVerdict | None,
        report: Path,
        push: bool,
        auto_approve: str | None = None,
        sensitive: bool = False,
    ) -> Outcome:
        wt = self.worktree_path(pr)
        if risk.tier == BLOCKED:
            self.state.update(pr.id, status="failed", reason="blocked")
            return Outcome(pr.id, "blocked", risk, f"see {report}")

        if push:
            if not github.available(self.repo):
                self.state.update(pr.id, status="awaiting_approval")
                return Outcome(pr.id, "awaiting_approval", risk,
                               "gh CLI not available/authenticated; branch kept locally")
            self.write_docs(pr, wt, approved=None)
            github.push(wt, pr.branch)
            url = github.open_pr(self.repo, self.policy.base_branch, pr.branch,
                                 f"{pr.id}: {pr.title}", report.read_text(encoding="utf-8"),
                                 [f"risk:{risk.tier}"])
            if risk.tier == GREEN and (not sensitive or self.policy.merge.get("auto_merge_sensitive", False)):
                github.enable_automerge(self.repo, url)
            self.state.update(pr.id, status="pr_open", url=url)
            return Outcome(pr.id, "pr_open", risk, url)

        # local mode
        if self._can_local_auto_merge(risk, review, auto_approve, sensitive):
            out = self.approve(pr, auto=True, tier=risk.tier)
            if out.status == "merged":
                return out
            log.warning("[%s] auto-merge failed: %s", pr.id, out.message)
            self.state.update(pr.id, status="awaiting_approval")
            return Outcome(pr.id, "awaiting_approval", risk, f"auto-merge failed: {out.message}")
        self.state.update(pr.id, status="awaiting_approval")
        hint = (f"report:  {report}\n"
                f"review:  git diff {self.policy.base_branch}...{pr.branch}\n"
                f"approve: foreman approve {pr.id}\n"
                f"revise:  foreman run --pr {pr.id} --revise [--note \"…\"]\n"
                f"reject:  foreman reject {pr.id}")
        return Outcome(pr.id, "awaiting_approval", risk, hint)

    # ------------------------------------------------------ approve / reject
    DOCS_ONLY_PATHS = ("docs/*", "*.md")

    def docs_only_move(self, old_base: str, head: str) -> list[str] | None:
        """Files changed on the base branch since ``old_base``, when every one of them is documentation
        (``merge.docs_only_paths``, default docs/* and *.md); None when any other file changed.

        Such a move cannot change what the gates tested, so approve may rebase onto it without a new check.
        """
        from foreman.diffstat import _match

        files = [f for f in gitops.git("diff", "--name-only", old_base, head, cwd=self.repo).splitlines() if f]
        patterns = tuple(self.policy.merge.get("docs_only_paths") or self.DOCS_ONLY_PATHS)
        if files and all(_match(f, patterns) for f in files):
            return files
        return None

    def approve(self, pr: RoadmapPR, auto: bool = False, tier: str = GREEN) -> Outcome:
        if not gitops.branch_exists(self.repo, pr.branch):
            return Outcome(pr.id, "failed", message=f"branch {pr.branch} not found")
        base = self.policy.base_branch
        # Preconditions first: a failure here must leave the branch exactly as it was (no docs commit yet).
        if gitops.current_branch(self.repo) != base:
            return Outcome(pr.id, "failed", message=f"main working copy must be on '{base}' to merge")
        if not gitops.is_clean(self.repo):
            return Outcome(pr.id, "failed", message="main working copy has uncommitted changes; commit or stash first")
        # The gates and the review ran on one commit. A commit added to the branch afterwards (by hand) was never
        # checked; approving it would merge untested code (F-08). PRs checked before F-08 have no checked_sha.
        # foreman's own docs commit at the tip (left by an earlier approve that failed later) is not such a
        # commit: write_docs drops and rewrites it.
        checked = self.state.get(pr.id).get("checked_sha")
        tip = gitops.rev_parse(self.repo, pr.branch)
        if checked and tip != checked and self._is_docs_commit(self.repo, pr.branch):
            if gitops.rev_parse(self.repo, f"{pr.branch}~1") == checked:
                tip = checked
        if checked and tip != checked:
            return Outcome(pr.id, "failed", message=(
                f"{pr.branch} changed after its checks ({checked[:8]} -> {tip[:8]}); the new commits were not "
                f"tested or reviewed. Re-check it with:\n"
                f"  foreman run --pr {pr.id} --recheck   (gates + review, no implementer)"))
        # The gates ran on top of a specific base. If main moved since, the merged result was never tested,
        # unless main moved only in documentation: then the tested code is unchanged and a rebase is enough.
        head = gitops.rev_parse(self.repo, base)
        old_base = gitops.git("merge-base", base, pr.branch, cwd=self.repo)
        docs_moved = None
        if old_base != head:
            docs_moved = self.docs_only_move(old_base, head)
            if docs_moved is None:
                return Outcome(pr.id, "failed", message=(
                    f"{base} moved since {pr.id} was checked; the combination is untested. Re-check it with:\n"
                    f"  foreman run --pr {pr.id} --revise   (rebases + re-runs all gates)"))
        msg = self.work_message(pr)
        wt = self.worktree_path(pr)
        gitops.add_worktree(self.repo, wt, pr.branch, head)
        if docs_moved is not None:
            self.drop_docs_commit(wt)
            try:
                gitops.rebase(wt, head)
            except gitops.GitError as e:
                return Outcome(pr.id, "failed", message=(
                    f"{base} moved only in docs ({', '.join(docs_moved[:5])}) but the rebase conflicts: {e}\n"
                    f"  foreman run --pr {pr.id} --revise"))
            log.info("[%s] %s moved only in docs (%s): rebased without re-running the gates",
                     pr.id, base, ", ".join(docs_moved[:5]))
            self.state.update(pr.id, checked_sha=gitops.rev_parse(wt, "HEAD"), base=head)
        self.write_docs(pr, wt, approved=f"auto ({tier})" if auto else "human")
        if pr.id not in gitops.pr_ids_in(msg):
            msg += f"\n\n{gitops.trailer('PR')}: {pr.id}\n"
        approved = gitops.trailer("Approved")
        msg = msg.rstrip() + (f"\n{approved}: auto ({tier})\n" if auto else f"\n{approved}: human\n")
        try:
            sha = gitops.squash_merge(self.repo, pr.branch, self.policy.base_branch, msg)
        except gitops.GitError as e:
            # leave the branch as it was checked: the docs commit is rewritten by the next approve anyway
            self.drop_docs_commit(wt)
            return Outcome(pr.id, "failed", message=str(e))
        gitops.remove_worktree(self.repo, self.worktree_path(pr), pr.branch)
        self.state.update(pr.id, status="merged", merge_sha=sha)
        return Outcome(pr.id, "merged", message=f"merged into {self.policy.base_branch} as {sha[:8]}")

    def reject(self, pr: RoadmapPR) -> Outcome:
        gitops.remove_worktree(self.repo, self.worktree_path(pr), pr.branch)
        self.state.record_rejection(pr.id)
        return Outcome(pr.id, "rejected", message="branch and worktree removed")
