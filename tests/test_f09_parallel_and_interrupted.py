"""F-09: review parts run in parallel (results in order), interrupted runs are visible, the Mac stays awake."""

from __future__ import annotations

import re
import sys
import threading
import time

from tools.foreman import agents
from tools.foreman import state as state_mod
from tools.foreman.risk import Issue, ReviewVerdict
from tools.foreman.state import State, lock_held, run_lock
from tools.foreman.tests.test_f09_converging_revise import _pipe, _repo


def _big_change(wt):
    for i in range(4):
        (wt / f"app/m{i}.py").write_text("".join(f"v{i}_{n} = {n}\n" for n in range(400)))


def _run_parallel(policy, tmp_path, monkeypatch, parallel):
    repo = _repo(tmp_path)
    pipe = _pipe(policy, repo, tmp_path, max_diff_chars=8000, max_file_diff_chars=8000,
                 max_review_parts=10, parallel_parts=parallel)
    live, peak, lock = [0], [0], threading.Lock()

    def implementer(pr, spec, policy, wt, log_path, feedback=None, revision=False):
        from tools.foreman import proc
        from tools.foreman.progress import AgentStream
        _big_change(wt)
        st = AgentStream("implementer", pr.id, wt)
        st.response = "done"
        return proc.ProcResult(0, ""), {"total_tokens": 1}, st

    def reviewer(pr, spec, diff, policy, wt, log_path, context="", checks="", model=None, previous=""):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.2)
        with lock:
            live[0] -= 1

        m = re.search(r"REVIEW PART (\d+) OF", diff)
        part = int(m.group(1)) if m else 1
        return (ReviewVerdict(True, issues=[Issue("minor", f"note from part {part}")], reviewers=["r"]),
                {"total_tokens": 10})

    monkeypatch.setattr(agents, "run_implementer", implementer)
    monkeypatch.setattr(agents, "run_reviewer", reviewer)
    monkeypatch.setattr("tools.foreman.pipeline.Pipeline.spec", lambda self, pr: "spec text")
    out = pipe.run(pipe.backlog.get("PR-20"), force=True, no_refresh=True)
    return pipe, out, peak[0]


def test_parts_are_reviewed_in_parallel_and_merged_in_order(policy, tmp_path, monkeypatch):
    pipe, out, peak = _run_parallel(policy, tmp_path, monkeypatch, parallel=3)
    assert out.status == "awaiting_approval", out.message
    concerns = pipe.state.get("PR-20")["review_concerns"]
    parts = [c for c in concerns if "note from part" in c]
    assert len(parts) >= 3 and parts == sorted(parts)  # every part, in part order
    assert 2 <= peak <= 3
    assert pipe.state.get("PR-20")["tokens"]["reviewer"]["total_tokens"] == 10 * len(parts)


def test_parallel_parts_1_reviews_one_after_another(policy, tmp_path, monkeypatch):
    _, out, peak = _run_parallel(policy, tmp_path, monkeypatch, parallel=1)
    assert out.status == "awaiting_approval" and peak == 1


def test_stale_in_progress_becomes_interrupted(tmp_path):
    st = State(tmp_path / "state.json")
    st.update("PR-1", status="in_progress")
    st.update("PR-2", status="awaiting_approval")
    assert st.mark_interrupted() == ["PR-1"]
    assert st.get("PR-1")["status"] == "interrupted" and "--revise" in st.get("PR-1")["reason"]
    assert st.get("PR-2")["status"] == "awaiting_approval"
    assert st.in_flight(set()) == ["PR-1", "PR-2"]  # an interrupted PR still needs a decision


def test_lock_held_tells_a_live_run_from_a_dead_one(tmp_path):
    assert not lock_held(tmp_path)
    with run_lock(tmp_path):
        assert lock_held(tmp_path)
    assert not lock_held(tmp_path)


def test_cli_marks_interrupted_runs_when_it_takes_the_lock(tmp_path, monkeypatch, caplog):
    from tools.foreman import cli

    st = State(tmp_path / "state.json")
    st.update("PR-7", status="in_progress")

    class P:
        pass
    p = P()
    p.state = st
    p.policy = type("Pol", (), {"work_dir": tmp_path})()
    monkeypatch.setattr(cli, "_setup", lambda: p)
    monkeypatch.setattr(cli, "production_checkout", lambda root: None)
    monkeypatch.setitem(cli.COMMANDS, "sweep", lambda p, args: 0)
    monkeypatch.setenv("FOREMAN_NO_CAFFEINATE", "1")
    caplog.set_level("WARNING", logger="foreman")
    assert cli.main(["sweep"]) == 0
    assert st.get("PR-7")["status"] == "interrupted"
    assert "PR-7 was interrupted" in caplog.text


def test_keep_awake_runs_caffeinate_on_macos_only(monkeypatch):
    calls = []

    class FakeProc:
        def __init__(self, cmd, **kw):
            calls.append(cmd)
            self.done = False

        def poll(self):
            return 0 if self.done else None

        def terminate(self):
            self.done = True
            calls.append("terminated")

    import subprocess
    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/caffeinate")
    monkeypatch.delenv("FOREMAN_NO_CAFFEINATE", raising=False)

    monkeypatch.setattr(sys, "platform", "darwin")
    with state_mod.keep_awake() as how:
        assert how == "caffeinate -i"
    assert calls[0][:3] == ["/usr/bin/caffeinate", "-i", "-w"] and calls[-1] == "terminated"

    calls.clear()
    monkeypatch.setenv("FOREMAN_NO_CAFFEINATE", "1")
    with state_mod.keep_awake() as how:
        assert how is None
    monkeypatch.delenv("FOREMAN_NO_CAFFEINATE")
    monkeypatch.setattr(sys, "platform", "linux")
    with state_mod.keep_awake() as how:
        assert how is None
    with state_mod.keep_awake(enabled=False) as how:
        assert how is None
    assert calls == []
