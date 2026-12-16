"""Text rendering of an abandoned marker's diagnostic, built from the released record only."""

from __future__ import annotations

from clo.models.abandon_envelope import (
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
)
from clo.models.experiment import ExperimentRecord

_SEVERITIES = ("high", "medium", "low")


def format_score(score: float | None) -> str:
    return "unknown" if score is None else f"{score:g}"


def format_detail(record: ExperimentRecord) -> str:
    """One counts-only line: attempts, objection counts by severity, repairs or retries."""
    envelope = record.abandon_envelope
    if isinstance(envelope, ProposerCheckBurnoutPayload):
        counts = envelope.objection_counts
        by_severity = ", ".join(f"{counts[s]} {s}" for s in _SEVERITIES if counts.get(s))
        total = sum(counts.values())
        attempts = f"{envelope.proposer_attempts} proposer attempt(s)"
        if total == 0:
            return attempts
        objections = f"{total} objection(s)" + (f" ({by_severity})" if by_severity else "")
        return f"{attempts}, {objections}"
    if isinstance(envelope, RepairBurnoutPayload):
        return f"{envelope.repair_attempts} repair attempt(s)"
    if isinstance(envelope, RoleMalformedPayload):
        return f"{envelope.retry_count} schema retry(ies)"
    return "no counts recorded"


def measured_parent_text(record: ExperimentRecord, *, short: bool) -> str:
    if record.measured_parent is None:
        return "not recorded"
    sha = record.measured_parent[:7] if short else record.measured_parent
    score = format_score(record.primary_before)
    return f"{sha} ({score})" if short else f"{sha} (score {score})"
