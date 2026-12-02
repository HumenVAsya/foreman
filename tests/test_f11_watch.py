"""F-11: drift compares the release in production with the newest earlier release that had enough traffic."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from foreman import drift, watch
from foreman.backlog import Backlog
from foreman.config import load_policy

CFG = watch.settings({"cmd": "x"})


def m(value, n=50, better="up", kind="rate", label=None):
    d = {"value": value, "n": n, "better": better, "kind": kind}
    if label:
        d["label"] = label
    return d


# ------------------------------------------------------------------------------------------------ judge
@pytest.mark.parametrize("before,after,verdict", [
    (m(0.95), m(0.89), "worse"),          # rate down 6 pp, higher is better
    (m(0.95), m(0.92), "same"),           # 3 pp < 5 pp
    (m(0.89), m(0.95), "better"),
    (m(0.05, better="down"), m(0.11, better="down"), "worse"),   # complaint rate up 6 pp
    (m(8.0, kind="number", better="down"), m(10.5, kind="number", better="down"), "worse"),  # +31 %
    (m(8.0, kind="number", better="down"), m(9.0, kind="number", better="down"), "same"),    # +12.5 %
    (m(8.0, kind="number", better="down"), m(5.0, kind="number", better="down"), "better"),
    (m(0.95, n=4), m(0.50), "too-few"),
    (None, m(0.5), "too-few"),
    (m(0.0, kind="number"), m(3.0, kind="number"), "same"),  # no relative change from zero
])
def test_judge(before, after, verdict):
    assert watch.judge(before, after, CFG) == verdict


def test_thresholds_come_from_the_config():
    strict = watch.settings({"cmd": "x", "rate_pp": 2, "relative_pct": 10, "min_samples": 3})
    assert watch.judge(m(0.95), m(0.92), strict) == "worse"
    assert watch.judge(m(8, kind="number", better="down"), m(9, kind="number", better="down"), strict) == "worse"
    assert watch.judge(m(0.95, n=4), m(0.80, n=4), strict) == "worse"


# ---------------------------------------------------------------------------------------------- compare
def test_compares_with_the_newest_earlier_release_that_had_traffic():
    data = {
        "rel-1": {"ok": m(0.96, n=80)},
        "rel-2": {"ok": m(0.50, n=2)},   # deployed for an hour: too few samples, skipped
        "rel-3": {"ok": m(0.88, n=40, label="landings ok")},
    }
    c = watch.compare("rel-3", ["rel-1", "rel-2"], data, CFG)
    assert c.previous == "rel-1"
    assert [x.metric for x in c.regressions] == ["ok"]
    assert "landings ok: 96.0% → 88.0%  ▼ worse  (n 80 → 40)" == c.changes[0].text()


def test_too_early_and_nothing_to_compare():
    c = watch.compare("rel-2", ["rel-1"], {"rel-1": {"ok": m(0.9)}, "rel-2": {"ok": m(0.9, n=3)}}, CFG)
    assert c.previous is None and "too early" in c.note
    c = watch.compare("rel-2", ["rel-1"], {"rel-1": {"ok": m(0.9, n=1)}, "rel-2": {"ok": m(0.9)}}, CFG)
    assert c.previous is None and "no earlier release" in c.note


def test_last_json_object_wins_over_progress_lines():
    out = "collecting…\n{not json\nreport: x\n" + json.dumps({"releases": {"rel-1": {}}}, indent=2)
    assert watch._last_json(out) == {"releases": {"rel-1": {}}}


# ------------------------------------------------------------------------------------------- drift check
def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _setup(tmp_path: Path, metrics: dict, watch_cfg: dict | None = None) -> Path:
    """dev repo with tags rel-1..rel-3, production checkout on rel-3, and a fake metrics command."""
    dev = tmp_path / "dev"
    dev.mkdir()
    _git(dev, "init", "-q", "-b", "main")
    _git(dev, "config", "user.email", "t@t")
    _git(dev, "config", "user.name", "t")
    (dev / "metrics.json").write_text(json.dumps({"releases": metrics}))
    script = dev / "metrics.py"
    script.write_text(
        "import json, sys\n"
        "data = json.load(open('metrics.json'))['releases']\n"
        "print('refreshing metrics …')\n"
        "print(json.dumps({'releases': {r: data.get(r, {}) for r in sys.argv[1:]}}))\n")
    cfg = {"cmd": f"{sys.executable} metrics.py {{releases}}", "min_samples": 10}
    cfg.update(watch_cfg or {})
    (dev / "docs").mkdir()
    (dev / "docs/roadmap.yaml").write_text("prs: []\n")
    (dev / "foreman.yaml").write_text(yaml.safe_dump({
        "base_branch": "main", "drift": {"prod_path": "../prod", "watch": cfg}}))
    _git(dev, "add", "-A")
    for i in (1, 2, 3):
        _git(dev, "commit", "-q", "--allow-empty", "-m", f"c{i}")
        _git(dev, "tag", "-a", f"rel-{i}", "-m", f"rel-{i}")
    _git(tmp_path, "clone", "-q", str(dev), "prod")
    _git(tmp_path / "prod", "checkout", "-q", "rel-3")
    return dev


def _watch(dev: Path) -> list[drift.Finding]:
    policy = load_policy(dev)
    return drift.run(policy, Backlog.load(policy.roadmap_yaml), checks=(drift.check_watch,)).findings


def test_drift_reports_a_regression_of_the_release_in_production(tmp_path):
    dev = _setup(tmp_path, {
        "rel-1": {"ok": m(0.96, n=80, label="landings ok"), "minutes": m(8, n=30, kind="number", better="down")},
        "rel-2": {"ok": m(0.5, n=1)},
        "rel-3": {"ok": m(0.86, n=40, label="landings ok"), "minutes": m(8.4, n=12, kind="number", better="down")},
    })
    found = {f.id: f for f in _watch(dev)}
    reg = found["watch:regressed:rel-3:ok"]
    assert reg.severity == "warn" and "rel-3 vs rel-1" in reg.title and "96.0% → 86.0%" in reg.title
    assert "minutes" in reg.detail and "docs/inbox.md" in reg.action
    summary = found["watch:rel-3"]
    assert summary.severity == "info" and "1 worse, 0 better" in summary.title


def test_drift_watch_without_regressions_is_info_only(tmp_path):
    dev = _setup(tmp_path, {"rel-2": {"ok": m(0.95, n=50)}, "rel-3": {"ok": m(0.96, n=50)}})
    found = _watch(dev)
    assert [f.severity for f in found] == ["info"] and "0 worse" in found[0].title


def test_a_failing_metrics_command_is_a_warning_not_a_crash(tmp_path):
    dev = _setup(tmp_path, {}, {"cmd": f"{sys.executable} -c 'import sys; sys.exit(3)'"})
    (f,) = _watch(dev)
    assert f.id == "watch:failed" and f.severity == "warn" and "exit 3" in f.title


def test_watch_is_off_without_a_command(tmp_path):
    dev = _setup(tmp_path, {})
    raw = yaml.safe_load((dev / "foreman.yaml").read_text())
    del raw["drift"]["watch"]
    (dev / "foreman.yaml").write_text(yaml.safe_dump(raw))
    assert _watch(dev) == []
