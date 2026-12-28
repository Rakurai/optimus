from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from clo.models.evaluation import ConstraintStatus, EvaluationResult, is_feasible

AbandonReason = Literal[
    "proposal_malformed",
    "response_too_long",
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
    "response_too_long": "propose",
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
    outcome: Literal["measured", "unscored", "abandoned"] = "measured"
    request: str = ""
    """The instruction this try applied; empty for an experiment's own try."""
    hypothesis: str = ""
    metrics_after: dict[str, float] = Field(default_factory=dict)
    lesson: str = ""
    primary_metric: str = ""
    primary_after: float | None = None
    commit_sha: str = ""
    abandon_reason: str = ""
    abandon_attempts: int = 0
    abandon_cause: str = ""
    """The failure text behind an abandonment, as committed; empty for a card or when none."""
    check_retries: int | None = None
    repairs: int | None = None
    output_subpath: str = ""
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: str | None = None
    goal: str = ""
    """``CLO-Goal`` of an experiment try; empty for a change."""
    evaluator_feedback: str = ""
    """The evaluator's feedback for the try, as committed; empty when there was none."""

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


class RunStatus(StrEnum):
    running = "running"
    completed = "completed"
    aborted = "aborted"


class CompletionReason(StrEnum):
    """Why a run ended: a stop condition fired, a change was made, or it ended with no commit.

    ``abandoned`` (a change that could not produce a candidate) and ``missing_inputs`` (a required
    platform value is unset) accompany ``aborted``.
    """

    converged = "converged"
    budget_exhausted = "budget_exhausted"
    halted = "halted"
    changed = "changed"
    abandoned = "abandoned"
    missing_inputs = "missing_inputs"
