"""The audit seam: an append-only record with identifiers and timing, no content."""

from __future__ import annotations

import json
from pathlib import Path

from clo.core.audit import AuditLog


def test_records_are_appended_to_the_run_log(tmp_path: Path) -> None:
    log = AuditLog(tmp_path, "run-1")

    for outcome in ("completed", "failed"):
        log.append(
            experiment_id="exp-001",
            role="experimenter",
            endpoint="default",
            outcome=outcome,  # type: ignore[arg-type]
            duration_seconds=0.5,
        )

    lines = (tmp_path / "clo" / "output" / "run-1" / "audit.jsonl").read_text().splitlines()
    records = [json.loads(line) for line in lines]
    assert [r["outcome"] for r in records] == ["completed", "failed"]
    assert set(records[0]) == {
        "run_id",
        "experiment_id",
        "role",
        "endpoint",
        "outcome",
        "duration_seconds",
    }
    assert records[0]["run_id"] == "run-1"
