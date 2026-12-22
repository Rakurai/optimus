"""The caller contract's documents: what a caller reads back from ``clo``.

``docs/caller-contract.md`` owns the spelling of every key and every closed set here. This module
holds shape only. A document type carries the keys the contract spells for it, and a key that
does not apply is absent, so each optional member defaults to ``None`` and is dropped on dump.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from clo.models.plugin import AnswerValue, FailureFact, Observation, OutputRecord

OperationName = Literal[
    "start",
    "change",
    "optimize",
    "continue",
    "run",
    "apply",
    "history",
    "show",
    "evidence",
    "status",
    "validate",
    "schema",
]
Stage = Literal[
    "input",
    "project_state",
    "proposal",
    "build",
    "check",
    "execution",
    "observation",
    "evaluation",
    "persistence",
    "apply",
]
ErrorCategory = Literal["refusal", "abandonment", "halt", "interruption"]
Disposition = Literal[
    "succeeded", "finished_unapplied", "merged", "refused", "abandoned", "halted", "interrupted"
]
ErrorCode = Literal[
    "INVALID_REQUEST",
    "NOT_A_PROJECT",
    "DESTINATION_NOT_EMPTY",
    "BRANCH_NOT_FOUND",
    "REVISION_NOT_FOUND",
    "OPTIMIZATION_NOT_FOUND",
    "DIRTY_CHECKOUT",
    "BRANCH_IN_USE",
    "RUN_IN_PROGRESS",
    "TARGET_RESERVED",
    "TARGET_MOVED",
    "PLUGIN_UNAVAILABLE",
    "NOT_A_RECORD",
    "INVALID_FILE",
    "INPUT_MISSING",
    "RUBRIC_CONFLICT",
    "REFERENCE_MISSING",
    "RELATIVE_CONDITION_UNDEFINED",
    "OPTIMIZATION_UNFINISHED",
    "OPTIMIZATION_FINISHED",
    "ALREADY_APPLIED",
    "NOT_A_MEMBER",
    "CHANGE_ABANDONED",
    "EXECUTION_FAILED",
    "PROPOSAL_UNAVAILABLE",
    "INFRASTRUCTURE_UNAVAILABLE",
    "AUTHENTICATION_FAILED",
    "STREAM_BROKEN",
    "DEADLINE_EXCEEDED",
    "PERSISTENCE_FAILED",
    "UNCLASSIFIED_HALT",
    "INTERRUPTED",
]

_EXIT_CODES: dict[ErrorCategory, int] = {
    "refusal": 1,
    "abandonment": 1,
    "halt": 2,
    "interruption": 130,
}

_DISPOSITIONS: dict[ErrorCategory, Disposition] = {
    "refusal": "refused",
    "abandonment": "abandoned",
    "halt": "halted",
    "interruption": "interrupted",
}

_ABANDONMENT_CODES: frozenset[ErrorCode] = frozenset({"CHANGE_ABANDONED", "EXECUTION_FAILED"})
_HALT_CODES: frozenset[ErrorCode] = frozenset(
    {
        "PROPOSAL_UNAVAILABLE",
        "INFRASTRUCTURE_UNAVAILABLE",
        "AUTHENTICATION_FAILED",
        "STREAM_BROKEN",
        "DEADLINE_EXCEEDED",
        "PERSISTENCE_FAILED",
        "UNCLASSIFIED_HALT",
    }
)


def category_for(code: ErrorCode) -> ErrorCategory:
    """The category of an error code (caller contract, error codes)."""
    if code in _ABANDONMENT_CODES:
        return "abandonment"
    if code in _HALT_CODES:
        return "halt"
    if code == "INTERRUPTED":
        return "interruption"
    return "refusal"


def disposition_for(category: ErrorCategory) -> Disposition:
    """The disposition an error of this category reports."""
    return _DISPOSITIONS[category]


def exit_code_for(category: ErrorCategory) -> int:
    """The process exit code of an error category (caller contract, exit codes)."""
    return _EXIT_CODES[category]


class _Document(BaseModel):
    """Base for every caller document: immutable, and no key the contract does not declare."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Counts(_Document):
    samples_requested: int
    samples_actual: int
    attempts: int
    completed: int
    abandoned: int


class Summary(_Document):
    summary_id: str
    value: AnswerValue | None = None
    total: int
    available: int
    missing: int


class BatchCounts(_Document):
    samples_requested: int
    samples_actual: int
    completed: int


EvidenceStatus = Literal["ok", "missing", "unreadable", "unsupported", "mismatched"]


class BatchEntry(_Document):
    """One batch as a listing reports it."""

    batch_id: str
    execution_id: str
    at: str
    time: str
    counts: BatchCounts
    sampling_limitation: Literal["single_realization"] | None = None
    failures: list[FailureFact]
    outputs: list[OutputRecord]
    observations: list[Observation]
    summaries: list[Summary]
    evidence_status: EvidenceStatus


class SourceCoverage(_Document):
    """How many answers one source of a combined view holds for a summary's question."""

    source: str
    total: int
    available: int
    missing: int


class CombinedSummary(Summary):
    """A summary over every source of a combined view, with the coverage of each source."""

    by_source: list[SourceCoverage]


class ExcludedBatch(_Document):
    """A named batch the combined view left out. It is never counted as zero."""

    batch_id: str
    reason: Literal["evidence", "context"]
    outcome: EvidenceStatus | None = None


class Combined(_Document):
    """The combined view of named batches, computed on request and stored nowhere."""

    at: str
    sources: list[str]
    summaries: list[CombinedSummary]
    excluded: list[ExcludedBatch]


class LastDurable(_Document):
    commit: str
    optimization_id: str | None = None
    try_id: str | None = None


class ErrorDocument(_Document):
    """The error document written to stderr. Section 3 of the contract spells its keys; the
    common keys that apply to an error are carried here."""

    operation: OperationName
    run_id: str | None = None
    disposition: Disposition
    branch: str | None = None
    target: str | None = None
    pinned_revision: str | None = None
    optimization_id: str | None = None
    try_id: str | None = None
    commit: str | None = None
    counts: Counts | None = None
    warnings: list[str] | None = None
    code: ErrorCode
    category: ErrorCategory
    stage: Stage
    message: str
    guidance: str
    last_durable: LastDurable | None = None
    lesson: str | None = None
    details: dict[str, JsonValue] | None = None


class RunResult(_Document):
    """The result of ``clo run``. ``combined`` is present only when ``combine`` was given."""

    operation: Literal["run"] = "run"
    run_id: str
    disposition: Literal["succeeded"] = "succeeded"
    pinned_revision: str
    at: str
    execution_id: str
    batch_id: str
    counts: Counts
    sampling_limitation: Literal["single_realization"] | None = None
    outputs: list[OutputRecord]
    observations: list[Observation]
    summaries: list[Summary]
    combined: Combined | None = None
    failures: list[FailureFact]
    warnings: list[str]


class BatchesResult(_Document):
    """The result of ``clo show --view batches``. ``combined`` is present only when asked for."""

    operation: Literal["show"] = "show"
    disposition: Literal["succeeded"] = "succeeded"
    batches: list[BatchEntry]
    combined: Combined | None = None
    warnings: list[str]


class StatusResult(_Document):
    """The result of ``clo status``. ``unfinished`` holds optimization cards, kept opaque until
    history spells them as a type."""

    operation: Literal["status"] = "status"
    disposition: Literal["succeeded"] = "succeeded"
    active: bool
    kind: Literal["change", "optimize", "run", "apply", "continue"] | None = None
    run_id: str | None = None
    branch: str | None = None
    at: str | None = None
    pinned_revision: str | None = None
    events_file: str | None = None
    unfinished: list[JsonValue]


EventKind = Literal[
    "operation_started",
    "try_started",
    "proposal_ready",
    "build_progress",
    "check_objection",
    "repair_started",
    "execution_started",
    "sample_available",
    "output_available",
    "observation_available",
    "evaluation_completed",
    "try_committed",
    "try_abandoned",
    "search_ended",
    "selection_applied",
    "operation_halted",
    "operation_interrupted",
    "operation_finished",
]


class EventLine(_Document):
    """One line of an event file (caller contract section 6)."""

    kind: EventKind
    run_id: str
    sequence: int
    time: str
    operation: OperationName
    optimization_id: str | None = None
    try_id: str | None = None
    execution_id: str | None = None
    attempt_id: str | None = None
    sample_id: str | None = None
    output_id: str | None = None
    payload: dict[str, JsonValue]
