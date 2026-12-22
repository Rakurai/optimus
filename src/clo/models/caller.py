"""Caller-side shapes that ``docs/caller-contract.md`` spells and the plugin contract does not.

This module holds shape only. It reuses ``Verification``, ``RoleUsage`` and ``EvidenceReference``
from ``clo.models.plugin`` and adds the readiness, conflict, per-sample, counting and outstanding
job records a caller reads. The caller contract owns the meaning of every member. Bounds below are
the slice design's own choices, not PRD behavior.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, NonNegativeInt, StringConstraints, model_validator

from clo.models.plugin import AnswerValue, _Shape

ReadinessKind = Literal["model", "environment", "server"]
ReadinessStatus = Literal["satisfied", "unsatisfied", "not_probed"]
ReadinessCode = Literal["MODEL_NOT_CONFIGURED", "ENVIRONMENT_MISSING", "SERVER_UNAPPROVED"]
ConflictCode = Literal["FROZEN_INPUT_PREVAILS", "CONTROL_PREVAILS", "RANDOMNESS_NOT_ELIGIBLE"]
SettingKind = Literal["control", "sampling", "supplied_input"]
AttemptOrigin = Literal["initial", "repair", "reexecution"]
ExclusionReason = Literal["evidence", "context"]

NonEmpty = Annotated[str, StringConstraints(min_length=1)]
Explanation = Annotated[str, StringConstraints(min_length=1, max_length=500)]
Uncertainty = Annotated[str, StringConstraints(min_length=1, max_length=500)]


class Readiness(_Shape):
    """One prerequisite of an entry of ``effective.readiness``. ``code`` is present exactly when
    the prerequisite is unsatisfied."""

    kind: ReadinessKind
    name: NonEmpty
    status: ReadinessStatus
    code: ReadinessCode | None = None

    @model_validator(mode="after")
    def _code_exactly_when_unsatisfied(self) -> Self:
        if (self.status == "unsatisfied") != (self.code is not None):
            raise ValueError("code is present exactly when status is unsatisfied")
        return self


class ControlConflict(_Shape):
    """One entry of ``details.conflicts`` of a ``CONTROL_CONFLICT`` document."""

    code: ConflictCode
    input: NonEmpty
    prevailing: NonEmpty
    explanation: Explanation


class RealizedSetting(_Shape):
    kind: SettingKind
    name: NonEmpty
    original: JsonValue
    submitted: JsonValue


class SampleSettings(_Shape):
    sample_id: NonEmpty
    settings: list[RealizedSetting]


class AttemptEntry(_Shape):
    attempt_id: NonEmpty
    origin: AttemptOrigin


class SourceCounts(_Shape):
    """Counts of one source of a combined summary. ``total = available + missing``, and a
    contradicted answer is in neither."""

    source: NonEmpty
    total: NonNegativeInt
    available: NonNegativeInt
    missing: NonNegativeInt
    verified: NonNegativeInt
    incomplete: NonNegativeInt
    contradicted: NonNegativeInt


class SummaryEntry(_Shape):
    """One declared summary of a result, record or batch entry. ``by_source`` appears only in a
    combined view."""

    summary_id: NonEmpty
    value: AnswerValue | None
    total: NonNegativeInt
    available: NonNegativeInt
    missing: NonNegativeInt
    verified: NonNegativeInt
    incomplete: NonNegativeInt
    contradicted: NonNegativeInt
    by_source: list[SourceCounts] = Field(default_factory=list)


class CombinedSummary(SummaryEntry):
    """A summary of the combined view: every count is the sum over ``by_source``."""

    by_source: list[SourceCounts]


class ExcludedBatch(_Shape):
    """A batch left out of the combined view. ``outcome`` is present for the evidence reason."""

    batch_id: NonEmpty
    reason: ExclusionReason
    outcome: NonEmpty | None = None

    @model_validator(mode="after")
    def _outcome_exactly_for_evidence(self) -> Self:
        if (self.reason == "evidence") != (self.outcome is not None):
            raise ValueError("outcome is present exactly when reason is evidence")
        return self


class ExcludedSample(_Shape):
    """A contradicted sample, listed here and in no reduction. ``source`` is ``recorded`` or a
    ``batch_id``."""

    sample_id: NonEmpty
    output_id: NonEmpty | None = None
    source: NonEmpty
    reason_code: NonEmpty | None = None


class CombinedView(_Shape):
    at: NonEmpty
    sources: list[NonEmpty]
    summaries: list[CombinedSummary]
    excluded: list[ExcludedBatch] = Field(default_factory=list)
    excluded_samples: list[ExcludedSample] = Field(default_factory=list)


class OutstandingJob(_Shape):
    """A job a halt or interruption left behind. At least one of ``last_state`` and
    ``uncertainty`` is present."""

    run_id: NonEmpty
    execution_id: NonEmpty
    attempt_id: NonEmpty
    sample_id: NonEmpty
    server: NonEmpty
    job: NonEmpty | None = None
    last_state: NonEmpty | None = None
    uncertainty: Uncertainty | None = None

    @model_validator(mode="after")
    def _state_or_uncertainty(self) -> Self:
        if self.last_state is None and self.uncertainty is None:
            raise ValueError("an outstanding job needs last_state or uncertainty")
        return self


__all__ = [
    "AttemptEntry",
    "CombinedSummary",
    "CombinedView",
    "ControlConflict",
    "ExcludedBatch",
    "ExcludedSample",
    "OutstandingJob",
    "Readiness",
    "RealizedSetting",
    "SampleSettings",
    "SourceCounts",
    "SummaryEntry",
]
