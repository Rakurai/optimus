"""JSON form of an experiment record: recorded facts only, plus local evidence availability."""

from __future__ import annotations

from typing import Any

from clo.models.experiment import ExperimentRecord

_NARRATIVE = ("hypothesis", "lesson", "evaluator_feedback", "abandon_cause")


def record_json(record: ExperimentRecord, evidence_is_available: bool) -> dict[str, Any]:
    """The record's fields without absent narrative, with ``evidence_available``."""
    data = record.model_dump()
    for key in _NARRATIVE:
        if not data[key]:
            del data[key]
    data["evidence_available"] = evidence_is_available
    return data
