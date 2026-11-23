"""Subprocess helper with a hard timeout that kills the whole process group.

Supports live line streaming (`on_line`) and periodic heartbeats (`on_tick`) so long steps are visible.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class ProcResult:
    returncode: int
    output: str
    timed_out: bool = False
    duration: float = 0.0

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def run(
    cmd: list[str] | str,
    cwd: Path,
    timeout: float,
    env: dict[str, str] | None = None,
    log_path: Path | None = None,
    on_line: Callable[[str], None] | None = None,
    on_tick: Callable[[float], None] | None = None,
    tick_every: float = 60.0,
) -> ProcResult:
    shell = isinstance(cmd, str)
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        shell=shell,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env={**os.environ, **(env or {})},
        start_new_session=True,  # own process group -> killable as a whole
    )
    lines: list[str] = []

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)
            if on_line is not None:
                try:
                    on_line(line.rstrip("\n"))
                except Exception:  # a display problem must never break the run
                    pass

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    timed_out = False
    deadline = started + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            break
        try:
            proc.wait(timeout=min(remaining, tick_every))
            break
        except subprocess.TimeoutExpired:
            if on_tick is not None:
                try:
                    on_tick(time.monotonic() - started)
                except Exception:
                    pass
    t.join(timeout=5)

    out = "".join(lines)
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(out, encoding="utf-8")
    return ProcResult(
        proc.returncode if not timed_out else -9, out, timed_out, time.monotonic() - started
    )


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60}m{seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"
