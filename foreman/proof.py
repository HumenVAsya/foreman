"""Do the PR's tests prove the change? (F-10)

The implementer writes both the code and its tests, so a test can pass for the wrong reason: it may not exercise the
change at all ("the oracle problem"). The reviewer judges this by reading; this module checks it by running.

The PR's added and changed test files are copied onto the untouched base commit, and the configured test command runs
only those modules there. A test that really proves a behaviour change cannot pass without the change:

- ``proves``          at least one of them fails (or cannot even be imported) on base: they depend on the change
- ``proves_nothing``  all of them pass on base: they would pass without the PR, so they do not prove it (risk points)
- ``inconclusive``    timed out, or nothing was collected: reported, no points
- ``skipped``         not configured, no changed test modules, or a change type where base must stay green
                      (refactors, docs, tests only)

Configured in the project's foreman.yaml:

    prove:
      cmd: "uv run pytest -q -p no:cacheprovider {files}"   # {files}: the changed test modules, shell-quoted
      timeout: 600
      modules: ["test_*.py", "*_test.py"]                  # which changed test_paths files are runnable modules
      skip_change_types: [architecture, docs, tests_only]   # base is expected to pass for these
"""

from __future__ import annotations

import logging
import shlex
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from foreman import gitops, proc
from foreman.backlog import RoadmapPR
from foreman.config import Policy
from foreman.diffstat import _match
from foreman.gates import junit_stats

log = logging.getLogger("foreman")

PROVES, PROVES_NOTHING, INCONCLUSIVE, SKIPPED = "proves", "proves_nothing", "inconclusive", "skipped"
DEFAULT_MODULES = ("test_*.py", "*_test.py")
DEFAULT_SKIP = ("architecture", "docs", "tests_only")
NO_TESTS_COLLECTED = 5  # pytest exit code


@dataclass
class Proof:
    status: str
    detail: str = ""
    modules: list[str] = field(default_factory=list)
    failing: list[str] = field(default_factory=list)  # test ids that fail on base
    total: int = 0

    def line(self) -> str:
        if self.status == PROVES:
            n = len(self.failing)
            what = f"{n} of {self.total} test(s) fail on base" if n else "the tests cannot run on base"
            return f"changed tests vs base: {what}, so they depend on the change ✔"
        if self.status == PROVES_NOTHING:
            return (f"changed tests vs base: all {self.total} test(s) in {len(self.modules)} module(s) PASS on base "
                    "without the change, so they do not prove it")
        return f"changed tests vs base: {self.status} ({self.detail})"

    def as_dict(self) -> dict:
        return asdict(self)


def config(policy: Policy) -> dict:
    return dict(policy.prove or {})


def changed_test_files(policy: Policy, wt: Path, base_sha: str) -> tuple[list[str], list[str]]:
    """(added/modified files under test_paths, of which runnable test modules), from base to HEAD."""
    cfg = config(policy)
    patterns = tuple(cfg.get("modules") or DEFAULT_MODULES)
    out = gitops.git("diff", "--name-status", "--no-renames", f"{base_sha}..HEAD", cwd=wt, check=False)
    files: list[str] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0][:1] not in ("A", "M"):
            continue
        path = parts[-1]
        if _match(path, policy.test_paths):
            files.append(path)
    modules = [f for f in files if any(fnmatch(f.rsplit("/", 1)[-1], p) for p in patterns)]
    return files, modules


def run(policy: Policy, repo: Path, wt: Path, base_sha: str, pr: RoadmapPR, log_dir: Path | None = None) -> Proof:
    cfg = config(policy)
    if not cfg.get("cmd"):
        return Proof(SKIPPED, "not configured (foreman.yaml prove.cmd)")
    skip = tuple(cfg.get("skip_change_types") or DEFAULT_SKIP)
    if pr.change_type in skip:
        return Proof(SKIPPED, f"change_type={pr.change_type}: base is expected to pass")
    files, modules = changed_test_files(policy, wt, base_sha)
    if not modules:
        return Proof(SKIPPED, "no added or changed test modules")

    path = Path(tempfile.mkdtemp(prefix=f"prove-{pr.id}-", dir=policy.worktrees_dir if
                                 policy.worktrees_dir.exists() else None))
    path.rmdir()  # git worktree add wants a path that does not exist yet
    log.info("[%s] tests vs base: %d changed test module(s) on %s …", pr.id, len(modules), base_sha[:8])
    try:
        gitops.add_detached_worktree(repo, path, base_sha)
        for f in files:  # the PR's version of every changed test file (modules, fixtures, helpers)
            dst = path / f
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wt / f, dst)
        fd, tmp = tempfile.mkstemp(suffix=".xml", prefix="prove-")
        xml = Path(tmp)
        xml.unlink(missing_ok=True)
        cmd = cfg["cmd"].replace("{files}", " ".join(shlex.quote(m) for m in modules)) + f" --junitxml={xml}"
        res = proc.run(cmd, cwd=path, timeout=float(cfg.get("timeout", 600)),
                       log_path=(log_dir / "tests-on-base.log") if log_dir else None)
        failing, total, _skipped = junit_stats(xml)
        xml.unlink(missing_ok=True)
    except gitops.GitError as e:
        return Proof(INCONCLUSIVE, f"could not prepare the base worktree: {e}", modules)
    finally:
        gitops.remove_worktree(repo, path)

    tail = " | ".join(l.strip() for l in res.output.splitlines()[-3:] if l.strip())[:300]
    if res.timed_out:
        return Proof(INCONCLUSIVE, "timed out on base", modules, total=total)
    if res.returncode == NO_TESTS_COLLECTED or (res.ok and total == 0):
        return Proof(INCONCLUSIVE, f"no tests collected on base: {tail}", modules)
    if res.ok:
        return Proof(PROVES_NOTHING, f"{total} test(s) pass on base", modules, total=total)
    if failing:
        return Proof(PROVES, f"{len(failing)} fail on base", modules, failing, total)
    # non-zero exit without failing test cases: import/collection error (the tests need code that base lacks)
    return Proof(PROVES, f"tests cannot run on base: {tail}", modules, total=total)
