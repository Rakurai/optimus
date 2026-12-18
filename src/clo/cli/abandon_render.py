"""Text rendering of an abandoned marker, built from the record alone."""

from __future__ import annotations

from clo.models.experiment import ExperimentRecord


def format_score(score: float | None) -> str:
    return "unknown" if score is None else f"{score:g}"


def format_detail(record: ExperimentRecord) -> str:
    """One counts-only line: the attempts that ran out, when the reason has any."""
    if record.abandon_reason == "proposer_check_burnout":
        return f"{record.abandon_attempts} proposer attempt(s)"
    if record.abandon_reason == "repair_burnout":
        return f"{record.abandon_attempts} repair attempt(s)"
    return "no counts recorded"


def measured_parent_text(record: ExperimentRecord, *, short: bool) -> str:
    if record.measured_parent is None:
        return "not recorded"
    sha = record.measured_parent[:7] if short else record.measured_parent
    score = format_score(record.primary_before)
    return f"{sha} ({score})" if short else f"{sha} (score {score})"
