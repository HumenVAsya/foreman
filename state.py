"""In-flight bookkeeping (.foreman/state.json). Merged status comes from git, not from here."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IN_FLIGHT = {"in_progress", "awaiting_approval", "pr_open"}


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

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
