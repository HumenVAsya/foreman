"""Live, human-readable progress for long steps (agent tool calls, gates, heartbeats)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from foreman import gitops
from foreman.proc import fmt_duration

log = logging.getLogger("foreman")

_PATH_KEYS = ("CommandLine", "TargetFile", "Path", "AbsolutePath", "SearchPath", "DirectoryPath",
              "Query", "query", "Url")
_ICONS = {
    "run_command": "$", "write_file": "✚", "write_to_file": "✚", "replace_file_content": "✎",
    "multi_replace_file_content": "✎", "sed_file": "✎", "edit_file": "✎", "view_file": "👁",
    "read_file": "👁", "list_dir": "📂", "find_by_name": "🔍", "grep_search": "🔍",
}


class AgentStream:
    """Parses `agy --output-format stream-json` events and logs a concise live feed."""

    def __init__(self, role: str, pr_id: str, worktree: Path, verbose: bool = True):
        self.role, self.pr_id, self.worktree, self.verbose = role, pr_id, worktree, verbose
        self.model: str | None = None
        self.tool_calls = 0
        self.last = "starting…"
        self.usage: dict[str, int] = {}
        self.final_usage: dict[str, int] | None = None
        self.status: str | None = None
        self.response = ""
        self.error = ""  # agy's own error (bad model, auth, quota): the agent never started working
        self._text: dict[int, str] = {}

    def _short(self, value: str) -> str:
        value = str(value).replace(str(self.worktree) + "/", "").replace(str(self.worktree), ".")
        return value.replace("\n", " ")[:140]

    def on_line(self, line: str) -> None:
        line = line.strip()
        if not line.startswith("{"):
            return
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = ev.get("event")
        if kind == "init":
            self.model = (ev.get("init") or {}).get("model")
            log.info("[%s] 🤖 %s started (model: %s)", self.pr_id, self.role,
                     self.model or "agy default, name not reported")
        elif kind == "step_update":
            self._step(ev.get("step_update") or {})
        elif kind == "result":
            res = ev.get("result") or {}
            self.status = res.get("status")
            self.error = str(res.get("error") or "")
            # agy's result.response concatenates every message of the run ("tests are running…" included);
            # the last message is the actual summary, so it wins when there is one.
            self.response = self.response or str(res.get("response") or "")
            if isinstance(res.get("usage"), dict):
                self.final_usage = res["usage"]

    def _step(self, step: dict) -> None:
        stype, state = step.get("step_type"), step.get("state")
        if isinstance(step.get("usage"), dict):
            for k, v in step["usage"].items():
                if isinstance(v, int):
                    self.usage[k] = self.usage.get(k, 0) + v
        if stype == "tool" and state == "ACTIVE":
            info = step.get("tool_info") or {}
            name = step.get("tool_name") or info.get("name") or "tool"
            params = info.get("parameters") or {}
            detail = next((params[k] for k in _PATH_KEYS if params.get(k)), "")
            self.tool_calls += 1
            self.last = f"{name} {self._short(detail)}".strip()
            if self.verbose:
                log.info("[%s]    %s %s %s", self.pr_id, _ICONS.get(name, "•"), name, self._short(detail))
        elif stype == "agent_response":
            idx = int(step.get("step_index", -1))
            self._text[idx] = self._text.get(idx, "") + (step.get("text_delta") or "")
            if state == "DONE":
                text = self._text.pop(idx, "").strip()
                if text:
                    self.response = text
                    if self.verbose:
                        log.info("[%s]    💬 %s", self.pr_id, text.replace("\n", " ")[:220])

    @property
    def unavailable(self) -> bool:
        """agy refused before doing anything (no tool call, no token): retrying cannot help."""
        used = (self.final_usage or self.usage or {}).get("total_tokens", 0)
        return self.status == "ERROR" and self.tool_calls == 0 and not used

    def tokens(self) -> dict[str, int] | None:
        return self.final_usage or (self.usage or None)

    def on_tick(self, elapsed: float) -> None:
        changed = len(gitops.git("status", "--porcelain", cwd=self.worktree, check=False).splitlines())
        log.info("[%s] ⏳ %s %s · %d tool calls · %d files changed · last: %s",
                 self.pr_id, self.role, fmt_duration(elapsed), self.tool_calls, changed, self.last)


_PYTEST_SUMMARY = re.compile(r"(\d+ (?:passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?)"
                             r"(?:, \d+ \w+)*) in [\d.]+s")


def pytest_summary(output: str) -> str:
    found = _PYTEST_SUMMARY.findall(output)
    return found[-1] if found else ""
