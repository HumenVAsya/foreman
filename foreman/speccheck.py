"""Spec check: is the spec good enough to hand to an implementer? (F-12)

Runs before any work (and as `foreman spec check PR-XX`). Two layers:

1. mechanical, always: required and recommended sections, acceptance criteria that name no test, acceptance tests
   outside the project's test paths, referenced files that do not exist (info: new files, or a stale spec);
2. a critic agent (optional, `spec_check.critic` in foreman.yaml; no tools): gaps, ambiguity, contradictions with
   the project context or recorded decisions, untestable criteria. Each issue comes with the question the owner
   should answer.

`spec_check.mode`: `warn` (default) reports and goes on; `block` stops `run` on an error (a missing required
section, or a critic blocker) until the spec is fixed or `--force` is given.

    spec_check:
      enabled: true
      mode: warn
      required_sections: [Why, Changes, Verification]
      recommended_sections: ["Not in this PR", Acceptance]
      decisions_dir: docs/decisions        # titles are shown to the critic
      critic:
        model: gemini-4-hydrogen-high
        timeout: 600
        sandbox: true
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from foreman import acceptance, proc
from foreman.backlog import RoadmapPR
from foreman.config import Policy, _agent
from foreman.diffstat import _match

log = logging.getLogger("foreman")

ERROR, WARN, INFO = "error", "warn", "info"
DEFAULT_REQUIRED = ("Why", "Changes", "Verification")
DEFAULT_RECOMMENDED = ("Not in this PR", "Acceptance")
_SEV = {"blocker": ERROR, "major": WARN, "minor": INFO}
_PATH_RE = re.compile(r"`((?:[\w.-]+/)+[\w.-]+\.(?:py|sh|ya?ml|toml|md|json|php|js|css|html|ini|cfg))(?:::[\w.:]+)?`")

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["ok", "gaps"]},
        "issues": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "severity": {"type": "string", "enum": list(_SEV)},
                "problem": {"type": "string"},
                "quote": {"type": "string"},
                "question": {"type": "string"},
            },
            "required": ["severity", "problem"],
        }},
        "summary": {"type": "string"},
    },
    "required": ["verdict", "issues", "summary"],
}


@dataclass
class SpecIssue:
    severity: str        # error | warn | info
    problem: str
    source: str = "check"  # check | critic
    quote: str = ""
    question: str = ""

    def text(self) -> str:
        q = f" — question: {self.question}" if self.question else ""
        return f"[{self.severity}] {self.problem}{q}"


@dataclass
class SpecCheck:
    issues: list[SpecIssue] = field(default_factory=list)
    critic: str = "off"  # off | ok | gaps | unavailable
    summary: str = ""
    criteria: int = 0

    @property
    def errors(self) -> list[SpecIssue]:
        return [i for i in self.issues if i.severity == ERROR]

    def count(self, severity: str) -> int:
        return sum(1 for i in self.issues if i.severity == severity)

    def line(self) -> str:
        return (f"spec check: {self.count(ERROR)} error(s), {self.count(WARN)} warning(s), "
                f"{self.criteria} acceptance criteria; critic: {self.critic}")

    def as_dict(self) -> dict:
        return asdict(self)


def config(policy: Policy) -> dict:
    return dict(policy.spec_check or {})


def enabled(policy: Policy) -> bool:
    return bool(config(policy).get("enabled"))


def blocking(policy: Policy, sc: SpecCheck) -> bool:
    return config(policy).get("mode", "warn") == "block" and bool(sc.errors)


def _has_section(spec: str, name: str) -> bool:
    n = re.escape(name)
    return bool(re.search(rf"\*\*{n}\b", spec, re.I) or re.search(rf"^#{{1,6}}\s*{n}\b", spec, re.I | re.M))


def _names(cfg: dict, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """An explicit empty list switches the check off; a missing key means the default."""
    value = cfg.get(key)
    return default if value is None else tuple(value)


def static_check(policy: Policy, pr: RoadmapPR, spec: str) -> tuple[list[SpecIssue], int]:
    cfg = config(policy)
    issues: list[SpecIssue] = []
    for name in _names(cfg, "required_sections", DEFAULT_REQUIRED):
        if not _has_section(spec, name):
            issues.append(SpecIssue(ERROR, f"required section '{name}' is missing"))
    for name in _names(cfg, "recommended_sections", DEFAULT_RECOMMENDED):
        if not _has_section(spec, name):
            issues.append(SpecIssue(WARN, f"section '{name}' is missing"
                                    + (": no acceptance criteria name a test, so nothing proves the PR does what it "
                                       "promises" if name.lower() == "acceptance" else "")))
    criteria = acceptance.parse(spec)
    for c in criteria:
        if not c.tests:
            issues.append(SpecIssue(WARN, f"acceptance criterion {c.index} names no test (`path.py::test_name`): "
                                    f"{c.text[:120]}"))
        for path, name in c.tests:
            if policy.test_paths and not _match(path, policy.test_paths):
                issues.append(SpecIssue(WARN, f"acceptance criterion {c.index}: `{path}` is not under the test "
                                        "paths (foreman.yaml test_paths)"))
    missing = sorted({p for p in _PATH_RE.findall(spec) if not (policy.repo_root / p).exists()})
    if missing:
        issues.append(SpecIssue(INFO, f"{len(missing)} referenced file(s) do not exist yet (new files, or a stale "
                                f"spec): {', '.join(missing[:8])}"))
    return issues, len(criteria)


def decision_titles(policy: Policy) -> str:
    d = policy.repo_root / config(policy).get("decisions_dir", "docs/decisions")
    if not d.is_dir():
        return "(none)"
    titles = []
    for f in sorted(d.glob("*.md")):
        first = next((l.strip("# ").strip() for l in f.read_text(encoding="utf-8", errors="replace").splitlines()
                      if l.strip()), f.stem)
        titles.append(f"- {f.name}: {first}")
    return "\n".join(titles) or "(none)"


def build_critic_prompt(policy: Policy, pr: RoadmapPR, spec: str, static: list[SpecIssue]) -> str:
    from foreman.agents import PROMPTS_DIR, _rel

    template = (PROMPTS_DIR / "spec_critic.md").read_text(encoding="utf-8")
    return template.format(
        pr_id=pr.id, title=pr.title, change_type=pr.change_type,
        depends_on=", ".join(pr.depends_on) or "-",
        verify=", ".join(f"`{c}`" for c in pr.verify) or "(none)",
        roadmap_md=_rel(policy.roadmap_md, policy.repo_root), spec=spec,
        project_context=policy.project_context or "(none configured)",
        decisions=decision_titles(policy),
        static="\n".join(f"- {i.text()}" for i in static) or "(none)",
    )


def parse_critic(output_json: dict | None) -> tuple[str, str, list[SpecIssue]]:
    if not isinstance(output_json, dict):
        return "unavailable", "the critic produced no JSON", []
    if output_json.get("status") == "ERROR" and output_json.get("error"):
        return "unavailable", f"agy error: {output_json['error']}"[:400], []
    data = output_json.get("structured_output")
    if data is None and isinstance(output_json.get("response"), str):
        text = output_json["response"]
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            try:
                data = json.loads(text[a: b + 1])
            except json.JSONDecodeError:
                data = None
    if data is None and "verdict" in output_json:
        data = output_json
    if not isinstance(data, dict) or data.get("verdict") not in ("ok", "gaps"):
        return "unavailable", "the critic returned no valid verdict", []
    issues = []
    for raw in data.get("issues") or []:
        if not isinstance(raw, dict) or not str(raw.get("problem") or "").strip():
            continue
        issues.append(SpecIssue(_SEV.get(str(raw.get("severity")), WARN), str(raw["problem"]).strip(), "critic",
                                str(raw.get("quote") or "").strip(), str(raw.get("question") or "").strip()))
    verdict = "gaps" if issues and data["verdict"] == "ok" and any(i.severity != INFO for i in issues) else data["verdict"]
    return verdict, str(data.get("summary") or ""), issues


def run_critic(policy: Policy, pr: RoadmapPR, spec: str, static: list[SpecIssue], cwd: Path,
               log_path: Path | None = None) -> tuple[str, str, list[SpecIssue], dict | None]:
    """(verdict, summary, issues, token usage). Never raises: failures are 'unavailable'."""
    from foreman import agents

    raw = config(policy).get("critic")
    if not raw:
        return "off", "", [], None
    s = _agent(raw)
    try:
        cmd = agents._base_cmd(s, build_critic_prompt(policy, pr, spec, static), "plan", disable_slash=False)
    except agents.AgentError as e:
        return "unavailable", str(e), [], None
    cmd += ["--json-schema", json.dumps(SCHEMA), "--print-timeout", f"{s.timeout}s"]
    if s.sandbox:
        cmd.append("--sandbox")
    res = proc.run(cmd, cwd=cwd, timeout=s.timeout + 60, log_path=log_path,
                   on_tick=lambda t: log.info("[%s] ⏳ spec critic %s", pr.id, proc.fmt_duration(t)), tick_every=30)
    if res.timed_out:
        return "unavailable", "the critic timed out", [], agents.usage_of(res.output)
    verdict, summary, issues = parse_critic(agents.envelope(res.output))
    return verdict, summary, issues, agents.usage_of(res.output)


def run(policy: Policy, pr: RoadmapPR, spec: str, cwd: Path | None = None, log_path: Path | None = None,
        critic: bool = True) -> tuple[SpecCheck, dict | None]:
    static, n = static_check(policy, pr, spec)
    sc = SpecCheck(issues=static, criteria=n)
    usage = None
    if critic:
        sc.critic, sc.summary, found, usage = run_critic(policy, pr, spec, static, cwd or policy.repo_root, log_path)
        sc.issues += found
    return sc, usage
