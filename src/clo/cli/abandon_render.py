"""Text rendering of an abandoned marker, built from the record alone."""

from __future__ import annotations

from clo.models.experiment import ExperimentRecord


def format_score(score: float | None) -> str:
    return "unknown" if score is None else f"{score:g}"


def format_detail(record: ExperimentRecord) -> str:
    """One counts-only line: the attempts that ran out, when the reason has any."""
    if record.abandon_reason == "check_burnout":
        return f"{record.abandon_attempts} check attempt(s)"
    if record.abandon_reason == "repair_burnout":
        return f"{record.abandon_attempts} repair attempt(s)"
    return "no counts recorded"
