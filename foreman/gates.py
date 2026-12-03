"""Quality gates with baseline comparison ("no new failures")."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

from foreman import proc
from foreman.config import Gate, Policy
from foreman.progress import pytest_summary

log = logging.getLogger("foreman")


@dataclass
class GateResult:
    name: str
    ok: bool
    timed_out: bool = False
    failures: list[str] = field(default_factory=list)  # pytest test ids, or lint violation keys
    tail: str = ""
    type: str = "command"
    total: int = 0      # pytest: test cases reported in junit (0 = unknown, e.g. old cached baselines)
    skipped: int = 0    # pytest: skipped/xfailed test cases


def normalize_test_id(test_id: str) -> str:
    """Make junit ids independent of pytest's rootdir.

    The same test is reported as 'test_x.Cls::name' or 'tests.test_x.Cls::name' depending on where
    pytest's config file lives. Keep everything from the first 'test_*' module segment onwards.
    """
    cls, sep, name = test_id.partition("::")
    parts = cls.split(".")
    for i, part in enumerate(parts):
        if part.startswith("test_") or part.endswith("_test"):
            return ".".join(parts[i:]) + sep + name
    return test_id


def junit_stats(xml_path: Path) -> tuple[list[str], int, int]:
    """(failed test ids, total test cases, skipped test cases) from a junit xml file."""
    if not xml_path.exists() or xml_path.stat().st_size == 0:
        return [], 0, 0
    root = ET.parse(xml_path).getroot()
    failed, total, skipped = [], 0, 0
    for tc in root.iter("testcase"):
        total += 1
        if tc.find("skipped") is not None:
            skipped += 1
        if tc.find("failure") is not None or tc.find("error") is not None:
            cls = tc.get("classname", "")
            raw = f"{cls}::{tc.get('name', '')}" if cls else tc.get("name", "")
            failed.append(normalize_test_id(raw))
    return sorted(set(failed)), total, skipped


def junit_failures(xml_path: Path) -> list[str]:
    return junit_stats(xml_path)[0]


def lint_violations(output: str, cwd: Path) -> list[str] | None:
    """Stable keys for ruff `--output-format json` violations (line numbers dropped, repeats numbered).

    None when the output is not ruff JSON (ruff missing, crashed, …).
    """
    # uvx may print download/progress lines first; the JSON array starts on its own line
    items = None
    lines = output.splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            try:
                items = json.loads("\n".join(lines[i:]))
                break
            except json.JSONDecodeError:
                continue
    if not isinstance(items, list):
        return None
    keys: list[str] = []
    seen: dict[str, int] = {}
    root = str(cwd.resolve())
    for it in items:
        path = str(it.get("filename", ""))
        if path.startswith(root):
            path = os.path.relpath(path, root)
        base = f"{path}::{it.get('code')}::{it.get('message', '')}"
        seen[base] = seen.get(base, 0) + 1
        keys.append(base if seen[base] == 1 else f"{base}#{seen[base]}")
    return sorted(keys)


def run_gate(gate: Gate, cwd: Path, log_dir: Path | None = None, label: str = "") -> GateResult:
    cmd = gate.cmd
    xml_path = None
    if gate.type == "pytest":
        fd, tmp = tempfile.mkstemp(suffix=".xml", prefix=f"gate-{gate.name}-")
        Path(tmp).unlink(missing_ok=True)
        xml_path = Path(tmp)
        cmd = f"{cmd} --junitxml={xml_path}"
    log_path = (log_dir / f"{gate.name}.log") if log_dir else None
    prefix = f"[{label}] " if label else ""
    log.info("%s  ▶ %s: %s", prefix, gate.name, gate.cmd[:120])
    res = proc.run(
        cmd, cwd=cwd, timeout=gate.timeout, log_path=log_path,
        on_tick=lambda t: log.info("%s  … %s still running (%s)", prefix, gate.name, proc.fmt_duration(t)),
    )
    failures, total, skipped = junit_stats(xml_path) if xml_path else ([], 0, 0)
    if xml_path:
        xml_path.unlink(missing_ok=True)
    ok = res.ok
    if gate.type == "lint":
        keys = lint_violations(res.output, cwd)
        if keys is None:
            log.warning("%s  lint gate %s produced no ruff JSON (is ruff available?)", f"[{label}] " if label else "",
                        gate.name)
            ok = False
        else:
            failures, ok = keys, not keys
    summary = pytest_summary(res.output) if gate.type == "pytest" else (
        f"{len(failures)} violation(s)" if gate.type == "lint" and ok is not None else "")
    mark = "✔" if ok else ("⏱" if res.timed_out else "✘")
    log.info("%s  %s %s (%s)%s", prefix, mark, gate.name, proc.fmt_duration(res.duration),
             f": {summary}" if summary else "")
    return GateResult(
        name=gate.name,
        ok=ok,
        timed_out=res.timed_out,
        failures=failures,
        tail="\n".join(res.output.splitlines()[-40:]),
        type=gate.type,
        total=total,
        skipped=skipped,
    )


def run_all(gate_list, cwd: Path, log_dir: Path | None = None, label: str = "") -> dict[str, GateResult]:
    return {g.name: run_gate(g, cwd, log_dir, label) for g in gate_list}


def must_pass(results: dict[str, GateResult]) -> list["Regression"]:
    """PR-specific verification commands: no baseline, they simply have to succeed."""
    return [
        Regression(name, "timed out" if r.timed_out else "verification command failed", r.tail)
        for name, r in results.items()
        if not r.ok
    ]


# --------------------------------------------------------------- baselines
def baseline_key(policy: Policy, sha: str) -> str:
    """Cache key: the base commit AND the gate definitions (changing a gate command invalidates the cache)."""
    spec = json.dumps([[g.name, g.cmd, g.type] for g in policy.gates])
    return f"{sha}-{hashlib.sha256(spec.encode()).hexdigest()[:8]}"


def did_not_run(r: GateResult) -> bool:
    """A lint/pytest gate that failed without a single parsed finding: the tool itself did not run (no network to
    fetch it, missing binary, crash). Its result says nothing about the code, so it is never a baseline: comparing
    against it would turn every existing violation into a "new" one."""
    return r.type in ("lint", "pytest") and not r.ok and not r.timed_out and not r.failures


def not_run(results: dict[str, GateResult]) -> list[str]:
    return [f"{n}: {(' '.join(r.tail.split()))[-240:]}" for n, r in results.items() if did_not_run(r)]


def load_baseline(policy: Policy, sha: str) -> dict[str, GateResult] | None:
    path = policy.baselines_dir / f"{baseline_key(policy, sha)}.json"
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    results = {k: GateResult(**v) for k, v in raw.items()}
    broken = not_run(results)
    if broken:  # cached by an older foreman: ignore it and compute the baseline again
        log.warning("cached baseline %s has gate(s) that did not run (%s): computing it again",
                    path.name, "; ".join(b.split(":")[0] for b in broken))
        return None
    return results


def save_baseline(policy: Policy, sha: str, results: dict[str, GateResult]) -> None:
    policy.baselines_dir.mkdir(parents=True, exist_ok=True)
    path = policy.baselines_dir / f"{baseline_key(policy, sha)}.json"
    path.write_text(json.dumps({k: asdict(v) for k, v in results.items()}, indent=2), encoding="utf-8")


@dataclass
class Regression:
    gate: str
    reason: str
    details: str = ""


def _norm(res: GateResult | None, ids) -> set[str]:
    if res is not None and res.type == "lint":
        return set(ids)
    return {normalize_test_id(f) for f in ids}


def regressions(
    current: dict[str, GateResult], baseline: dict[str, GateResult] | None
) -> list[Regression]:
    """Failures that did not exist on the baseline."""
    out: list[Regression] = []
    for name, res in current.items():
        base = (baseline or {}).get(name)
        if res.timed_out and not (base and base.timed_out):
            out.append(Regression(name, "timed out", res.tail))
            continue
        base_failures = _norm(res, base.failures if base else [])
        what = "new lint violation(s)" if res.type == "lint" else "new failing test(s)"
        if res.failures or base_failures:
            new = sorted(_norm(res, res.failures) - base_failures)
            if new:
                out.append(Regression(name, f"{len(new)} {what}", "\n".join(new[:50])))
            elif not res.ok and not res.failures:
                # base had failures, but now the tool produced no results at all: pytest crashed (collection/import
                # error) or the linter did not run (network, missing binary). That hides every failure.
                why = "did not run (no lint output)" if res.type == "lint" else "command failed (no test results)"
                out.append(Regression(name, why, res.tail))
            continue
        if not res.ok and (base is None or base.ok):
            out.append(Regression(name, "command failed", res.tail))
    return out


def red_base(baseline: dict[str, GateResult] | None, allowed: tuple[str, ...] = ()) -> list[str]:
    """Failures on the base commit that are not on the allow list (F-09: the base has to be green).

    A failure on main is invisible to "no new failures" checks: every PR inherits it and nobody fixes it.
    `allowed` holds "gate" (the whole gate may fail) or "gate::pattern" (fnmatch on the test id).
    """
    out: list[str] = []
    for name, res in (baseline or {}).items():
        if name in allowed:
            continue
        pats = [a.split("::", 1)[1] for a in allowed if a.startswith(name + "::")]
        if res.timed_out:
            out.append(f"{name}: timed out")
            continue
        fails = [f for f in _norm(res, res.failures) if not any(fnmatch.fnmatchcase(f, p) for p in pats)]
        if fails:
            shown = ", ".join(sorted(fails)[:5]) + (f" (+{len(fails) - 5} more)" if len(fails) > 5 else "")
            out.append(f"{name}: {len(fails)} failing on base: {shown}")
        elif not res.ok and not res.failures:
            out.append(f"{name}: command failed on base")
    return out


def count_findings(current: dict[str, GateResult], baseline: dict[str, GateResult] | None) -> list[str]:
    """Fewer tests or more skipped tests than on the base commit (pytest gates only)."""
    out = []
    for name, res in current.items():
        base = (baseline or {}).get(name)
        if res.type != "pytest" or base is None or not base.total or not res.total:
            continue
        if res.total < base.total:
            out.append(f"{name}: {base.total - res.total} fewer test(s) than base ({res.total} vs {base.total})")
        if res.skipped > base.skipped:
            out.append(f"{name}: {res.skipped - base.skipped} more skipped/xfailed test(s) than base")
    return out
