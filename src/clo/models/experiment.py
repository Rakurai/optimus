from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from clo.models.abandon_envelope import AbandonedEnvelope, AbandonStage
from clo.models.evaluation import ConstraintStatus, is_feasible


class CommitTrailers(BaseModel):
    run_id: str = Field(alias="CLO-Run")
    experiment_id: str = Field(alias="CLO-Experiment")
    outcome: str = Field(alias="CLO-Outcome")
    primary_metric: str = Field(alias="CLO-Primary-Metric")
    primary_before: str = Field(alias="CLO-Primary-Before")
    primary_after: str = Field(alias="CLO-Primary-After")

    model_config = {"populate_by_name": True}


class ExperimentRecord(BaseModel):
    run_id: str
    experiment_id: str
    outcome: Literal["success", "revise", "abandoned"] = "success"
    hypothesis: str
    change_description: str
    metrics_before: dict[str, float] = Field(default_factory=dict)
    metrics_after: dict[str, float] = Field(default_factory=dict)
    lesson: str = ""
    primary_metric: str = ""
    primary_before: float | None = None
    primary_after: float | None = None
    commit_sha: str = ""
    repair_attempts: int = 0
    abandon_reason: str = ""
    abandon_envelope: AbandonedEnvelope | None = None
    abandon_stage: AbandonStage | None = None
    measured_parent: str | None = None
    output_subpath: str = ""
    schema_version: int | None = None
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: str | None = None

    @property
    def feasible(self) -> bool:
        """True when every recorded constraint passed; no constraints is feasible."""
        return is_feasible(self.constraints)


class BaselineRecord(BaseModel):
    """The measured baseline recorded by a run branch's first commit."""

    run_id: str
    primary_metric: str = ""
    primary_score: float | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    commit_sha: str = ""
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: str | None = None

    @property
    def feasible(self) -> bool:
        """True when every recorded constraint passed; no constraints is feasible."""
        return is_feasible(self.constraints)


class RunStatus(StrEnum):
    running = "running"
    completed = "completed"
    stopped = "stopped"
    aborted = "aborted"


class CompletionReason(StrEnum):
    """Why an optimus run ended (PRD #50 D2, issue #54).

    A *sealed* union: the future meta-layer routes on this value, so adding
    members later would break exhaustive consumers. v1 reserves broadly —
    the values below the divider are defined but never populated by v1 code
    paths; they exist so the meta-layer can drop in discover/verify terminal
    semantics without a breaking enum change.

    v1-populated:
        converged            — a goal evaluator judged the trajectory done
                               (stall/plateau or ``target_score`` reached).
        budget_exhausted     — a budget cap was hit (``max_iterations`` or
                               ``max_abandoned_iterations``).
        halted               — the chain stopped on an error/burnout
                               (transient, Role halt, observer failure).
        abandoned_externally — a caller set ``RunConfig.cancel_event``.

    Reserved (defined, not populated in v1):
        goal_satisfied       — a non-metric ``GoalEvaluator`` (discover /
                               verify) declared its goal met.
        exhausted            — the search space was provably exhausted.
        stalled              — distinct from ``converged``: progress stopped
                               without reaching the goal.
    """

    converged = "converged"
    budget_exhausted = "budget_exhausted"
    halted = "halted"
    abandoned_externally = "abandoned_externally"

    # Reserved for the meta-layer — defined so the union is sealed now and
    # adding consumers later is not a breaking change. Not set by v1 code.
    goal_satisfied = "goal_satisfied"
    exhausted = "exhausted"
    stalled = "stalled"


class RunState(BaseModel):
    run_id: str
    status: RunStatus
    branch: str
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = Field(default_factory=dict)
    iterations_remaining: int | None = None
    stall_count: int = 0
