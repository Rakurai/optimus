"""Keep SDK transcripts and their review index private to an Optimus project."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from clo.core.project_store import write_atomic
from clo.models.plugin import Role, RoleUsage


@dataclass(frozen=True)
class SessionRef:
    root: Path
    iteration: str | None = None
    exploration: str | None = None
    run: str | None = None


class Transcript:
    """Index a fresh SDK session, including attempts without a final SDK response."""

    def __init__(
        self, ref: SessionRef, role: Role, model: str, provider: str, fallback: bool
    ) -> None:
        base = ref.root.resolve() / ".optimus" / "agents"
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.config = base / "config"
        self.config.mkdir(mode=0o700, exist_ok=True)
        self.id = str(uuid4())
        self.path = base / "index" / f"{self.id}.json"
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        self.meta: dict[str, object] = {
            "session_id": self.id,
            "role": role,
            "model": model,
            "provider": provider,
            "fallback": fallback,
            "iteration": ref.iteration,
            "exploration": ref.exploration,
            "run": ref.run,
            "started_at": datetime.now(UTC).isoformat(),
            "ended_at": None,
            "usage": None,
            "outcome": "running",
        }
        write_atomic(self.path, json.dumps(self.meta) + "\n")

    def finish(self, outcome: str, usage: RoleUsage | None = None) -> None:
        self.meta.update(
            outcome=outcome,
            ended_at=datetime.now(UTC).isoformat(),
            usage=usage.model_dump() if usage else None,
        )
        write_atomic(self.path, json.dumps(self.meta) + "\n")


def recover_transcripts(root: Path) -> None:
    """The writer lock has been recovered, so no local SDK session is still commissioned."""
    for path in (root / ".optimus" / "agents" / "index").glob("*.json"):
        entry = json.loads(path.read_text())
        if entry["outcome"] == "running":
            entry.update(outcome="interrupted", recovered_at=datetime.now(UTC).isoformat())
            write_atomic(path, json.dumps(entry) + "\n")
