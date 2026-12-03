"""Loading of the project config (foreman.yaml in the repository root) into a typed object."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CONFIG_NAME = "foreman.yaml"  # project-specific: lives in the repo that foreman works on, not in the engine


@dataclass(frozen=True)
class Gate:
    name: str
    cmd: str
    timeout: int = 600
    type: str = "command"  # "command" | "pytest"


@dataclass(frozen=True)
class AgentSettings:
    model: str | None = None
    effort: str | None = None
    timeout: int = 1800
    max_attempts: int = 3
    sandbox: bool = True
    skip_permissions: bool = True
    max_diff_chars: int = 60000
    # reviewer only: code around the diff (changed functions + call sites) sent with the diff
    max_context_chars: int = 40000
    # reviewer only: a second, stronger reviewer for risky PRs
    second_model: str | None = None
    second_when: tuple[str, ...] = ()  # sensitive | static_red | truncated | disagreement
    # reviewer only: listed by name instead of inlined (fixtures, data); and a per-file cap for huge diffs
    summarize_paths: tuple[str, ...] = ()
    max_file_diff_chars: int = 15000
    # reviewer only: a diff larger than max_diff_chars is reviewed in parts (each part in full, verdicts merged);
    # beyond this many parts the rest is not reviewed and the review is incomplete (F-08)
    max_review_parts: int = 6
    # reviewer only (F-09): parts reviewed at the same time (1 = one after another)
    parallel_parts: int = 3
    # reviewer only (F-09): revisions of one PR before foreman asks the owner to decide (approve, split, reject)
    max_revisions: int = 2


@dataclass(frozen=True)
class Policy:
    repo_root: Path
    base_branch: str
    roadmap_yaml: Path
    roadmap_md: Path
    work_dir: Path
    risk: dict[str, Any]
    sensitive_paths: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    test_paths: tuple[str, ...]
    gates: tuple[Gate, ...]
    implementer: AgentSettings
    reviewer: AgentSettings
    merge: dict[str, Any] = field(default_factory=dict)
    human_paths: tuple[str, ...] = ()   # touching these always needs a human (red)
    golden_paths: tuple[str, ...] = ()  # expected outputs of golden tests (PR-17)
    soak_from: str = "merge"            # "merge" | "release" (first rel-* tag containing the deps)
    release_tag_pattern: str = "rel-*"
    docs: dict[str, Any] = field(default_factory=dict)  # status blocks + change notes (docs_status.py)
    spec_refresh: AgentSettings | None = None           # check the spec against current code (spec_refresh.py)
    drift: dict[str, Any] = field(default_factory=dict)  # desired vs actual state checks (drift.py)
    # F-09: failures allowed on the base commit ("gate" or "gate::test-id pattern"); any other base failure stops runs
    base_allowed_failures: tuple[str, ...] = ()
    # project-specific review context (what a correct result means in this project), read into the reviewer prompt
    context_file: Path | None = None
    # F-10: run the PR's changed tests on the base commit (proof.py); empty = off
    prove: dict[str, Any] = field(default_factory=dict)
    # F-12: check the spec before any work (speccheck.py); empty = off
    spec_check: dict[str, Any] = field(default_factory=dict)

    @property
    def project_context(self) -> str:
        if self.context_file and self.context_file.exists():
            return self.context_file.read_text(encoding="utf-8").strip()
        return ""

    @property
    def worktrees_dir(self) -> Path:
        return self.work_dir / "worktrees"

    @property
    def reports_dir(self) -> Path:
        return self.work_dir / "reports"

    @property
    def baselines_dir(self) -> Path:
        return self.work_dir / "baselines"

    @property
    def state_file(self) -> Path:
        return self.work_dir / "state.json"


def _agent(raw: dict[str, Any] | None) -> AgentSettings:
    raw = raw or {}
    known = AgentSettings.__dataclass_fields__.keys()
    vals = {k: v for k, v in raw.items() if k in known}
    for key in ("second_when", "summarize_paths"):
        if key in vals:
            vals[key] = tuple(vals[key] or ())
    return AgentSettings(**vals)


def load_policy(repo_root: Path, path: Path | None = None) -> Policy:
    path = path or repo_root / CONFIG_NAME
    if not path.exists():
        raise FileNotFoundError(f"foreman config not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    gates = tuple(Gate(**g) for g in raw.get("gates", []))
    return Policy(
        repo_root=repo_root,
        base_branch=raw.get("base_branch", "main"),
        roadmap_yaml=repo_root / raw.get("roadmap_yaml", "docs/roadmap.yaml"),
        roadmap_md=repo_root / raw.get("roadmap_md", "docs/TECH_DEBT_ROADMAP.md"),
        work_dir=repo_root / raw.get("work_dir", ".foreman"),
        risk=raw.get("risk", {}),
        sensitive_paths=tuple(raw.get("sensitive_paths", [])),
        forbidden_paths=tuple(raw.get("forbidden_paths", [])),
        test_paths=tuple(raw.get("test_paths", [])),
        gates=gates,
        implementer=_agent(raw.get("implementer")),
        reviewer=_agent(raw.get("reviewer")),
        merge=raw.get("merge", {}),
        human_paths=tuple(raw.get("human_paths", [])),
        golden_paths=tuple(raw.get("golden_paths", [])),
        soak_from=str(raw.get("soak_from", "merge")),
        release_tag_pattern=str(raw.get("release_tag_pattern", "rel-*")),
        docs=raw.get("docs") or {},
        drift=raw.get("drift") or {},
        base_allowed_failures=tuple((raw.get("baseline") or {}).get("allowed_failures") or ()),
        context_file=repo_root / raw["context_file"] if raw.get("context_file") else None,
        prove=raw.get("prove") or {},
        spec_check=raw.get("spec_check") or {},
        spec_refresh=_agent(raw["spec_refresh"]) if (raw.get("spec_refresh") or {}).get("enabled", True)
        and raw.get("spec_refresh") else None,
    )
