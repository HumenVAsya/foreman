"""In-flight bookkeeping (.foreman/state.json). Merged status comes from git, not from here."""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

IN_FLIGHT = {"in_progress", "interrupted", "awaiting_approval", "pr_open"}
INTERRUPTED_REASON = ("foreman stopped in the middle of the run (Ctrl-C, closed terminal, sleep or crash); "
                      "continue with --revise or start over with reject")


class State:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, Any] = {"prs": {}}
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))

    def get(self, pr_id: str) -> dict[str, Any]:
        return self.data["prs"].get(pr_id, {})

    def update(self, pr_id: str, **fields: Any) -> None:
        entry = self.data["prs"].setdefault(pr_id, {})
        entry.update(fields)
        entry["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.save()

    def record_rejection(self, pr_id: str) -> None:
        """Forget the in-flight entry but keep what the bot thought of it (for `stats` calibration)."""
        entry = self.data["prs"].pop(pr_id, None) or {}
        self.data.setdefault("rejected", []).append({
            "pr": pr_id,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **{k: entry.get(k) for k in ("risk", "score", "attempts", "reviewer_approved", "tokens")},
        })
        self.save()

    def drop(self, pr_id: str) -> None:
        self.data["prs"].pop(pr_id, None)
        self.save()

    def in_flight(self, merged: set[str]) -> list[str]:
        return [
            pr_id
            for pr_id, e in self.data["prs"].items()
            if e.get("status") in IN_FLIGHT and pr_id not in merged
        ]

    def mark_interrupted(self) -> list[str]:
        """F-09: 'in_progress' entries left by a process that no longer runs. Call only while holding run_lock."""
        stale = [pr_id for pr_id, e in self.data["prs"].items() if e.get("status") == "in_progress"]
        for pr_id in stale:
            self.update(pr_id, status="interrupted", reason=INTERRUPTED_REASON)
        return stale

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def run_lock(work_dir: Path) -> Iterator[None]:
    """One foreman process per repository: two runs would share state.json and pick the same PR.

    An OS file lock (flock) on .foreman/run.lock: released automatically when the process exits or is killed.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    path = work_dir / "run.lock"
    fh = open(path, "a+", encoding="utf-8")
    try:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            holder = fh.read().strip() or "unknown"
            raise AlreadyRunning(f"another foreman process is running ({holder}); wait for it or stop it") from None
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid {os.getpid()}")
        fh.flush()
        yield
    finally:
        fh.close()


def lock_held(work_dir: Path) -> bool:
    """Whether a foreman process holds run.lock right now (without taking it)."""
    path = work_dir / "run.lock"
    if not path.exists():
        return False
    with open(path, "a+", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False


@contextmanager
def keep_awake(enabled: bool = True) -> Iterator[str | None]:
    """F-09: on macOS, keep the machine from idle-sleeping while this process runs (`caffeinate -i -w <pid>`).

    A sleeping laptop freezes agy and the gates mid-run. Disable with FOREMAN_NO_CAFFEINATE=1.
    Yields a short description of what was done (None if nothing).
    """
    import shutil
    import subprocess
    import sys

    proc = None
    if enabled and sys.platform == "darwin" and not os.environ.get("FOREMAN_NO_CAFFEINATE"):
        exe = shutil.which("caffeinate")
        if exe:
            try:
                proc = subprocess.Popen([exe, "-i", "-w", str(os.getpid())],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                proc = None
    try:
        yield "caffeinate -i" if proc else None
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
