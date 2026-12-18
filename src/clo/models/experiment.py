from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from clo.models.evaluation import ConstraintStatus, EvaluationResult, is_feasible

AbandonReason = Literal[
    "proposal_malformed",
    "lesson_malformed",
    "check_burnout",
    "repair_burnout",
    "primary_missing",
    "primary_malformed",
    "primary_nonfinite",
]

AbandonStage = Literal["propose", "check", "evaluate", "repair"]

_STAGE_BY_REASON: dict[str, AbandonStage] = {
    "proposal_malformed": "propose",
    "proposer_malformed": "propose",  # markers recorded before the rename stay readable
    "check_burnout": "check",
    "lesson_malformed": "evaluate",
    "repair_burnout": "repair",
    "primary_missing": "evaluate",
    "primary_malformed": "evaluate",
    "primary_nonfinite": "evaluate",
}


def primary_problem(result: EvaluationResult, primary_metric: str) -> AbandonReason | None:
    """Why ``result`` has no usable configured primary, or ``None`` when it has one (zero is one)."""
    if primary_metric in result.aggregate_metrics:
        return None
    problem = result.unusable_metrics.get(primary_metric)
    return f"primary_{problem}" if problem else "primary_missing"  # type: ignore[return-value]


class ExperimentRecord(BaseModel):
    run_id: str
    experiment_id: str
    outcome: Literal["measured", "abandoned"] = "measured"
    hypothesis: str = ""
    metrics_before: dict[str, float] = Field(default_factory=dict)
    metrics_after: dict[str, float] = Field(default_factory=dict)
    lesson: str = ""
    primary_metric: str = ""
    primary_before: float | None = None
    primary_after: float | None = None
    commit_sha: str = ""
    abandon_reason: str = ""
    abandon_attempts: int = 0
    check_retries: int | None = None
    repairs: int | None = None
    measured_parent: str | None = None
    output_subpath: str = ""
    schema_version: int | None = None
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def abandon_stage(self) -> AbandonStage | None:
        """The stage an abandoned iteration stopped at; ``None`` for a committed experiment."""
        return _STAGE_BY_REASON.get(self.abandon_reason)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def eligible(self) -> bool:
        """True for a measurement whose recorded constraints all passed (none is eligible)."""
        return self.outcome == "measured" and is_feasible(self.constraints)


class BaselineRecord(BaseModel):
    """The measured baseline recorded by a run branch's first commit."""

    run_id: str
    primary_metric: str = ""
    primary_score: float | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    commit_sha: str = ""
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def eligible(self) -> bool:
        """True when every recorded constraint passed; no constraints is eligible."""
        return is_feasible(self.constraints)


class RunStatus(StrEnum):
    running = "running"
    completed = "completed"
    aborted = "aborted"


class CompletionReason(StrEnum):
    """Why a run ended: a stop condition fired, the chain halted, or it stopped before iterating.

    The last three accompany ``aborted`` at exit 0: ``baseline_unusable`` (no usable primary score,
    nothing recorded), ``run_not_continuable`` (the run branch has no usable baseline record) and
    ``missing_inputs`` (a required platform value is unset).
    """

    converged = "converged"
    budget_exhausted = "budget_exhausted"
    halted = "halted"
    baseline_unusable = "baseline_unusable"
    run_not_continuable = "run_not_continuable"
    missing_inputs = "missing_inputs"


class RunState(BaseModel):
    run_id: str
    status: RunStatus
    branch: str
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = Field(default_factory=dict)
    iterations_remaining: int | None = None
    stall_count: int = 0
