"""The audit seam: one append-only record per model call (one conversation turn).

A record holds identifiers, the endpoint name, the outcome and the duration, and never prompt,
response or file content. The file is a run output and is never committed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

Outcome = Literal["completed", "failed", "cancelled"]


class AuditLog:
    """Appends records to ``<repo>/clo/output/<run_id>/audit.jsonl``."""

    def __init__(self, repo: Path, run_id: str) -> None:
        self.run_id = run_id
        self.path = repo / "clo" / "output" / run_id / "audit.jsonl"

    def append(
        self,
        *,
        experiment_id: str,
        role: str,
        endpoint: str,
        outcome: Outcome,
        duration_seconds: float,
    ) -> None:
        record = {
            "run_id": self.run_id,
            "experiment_id": experiment_id,
            "role": role,
            "endpoint": endpoint,
            "outcome": outcome,
            "duration_seconds": duration_seconds,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
