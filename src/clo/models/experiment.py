from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class ExperimentDecision(str, Enum):
    promoted = "promoted"
    rejected = "rejected"
    failed = "failed"


class CommitTrailers(BaseModel):
    run_id: str = Field(alias="CLO-Run")
    experiment_id: str = Field(alias="CLO-Experiment")
    decision: ExperimentDecision = Field(alias="CLO-Decision")
    primary_metric: str = Field(alias="CLO-Primary-Metric")
    primary_before: str = Field(alias="CLO-Primary-Before")
    primary_after: str = Field(alias="CLO-Primary-After")

    model_config = {"populate_by_name": True}


class ExperimentRecord(BaseModel):
    run_id: str
    experiment_id: str
    decision: ExperimentDecision
    hypothesis: str
    change_description: str
    metrics_before: dict[str, float] = Field(default_factory=dict)
    metrics_after: dict[str, float] = Field(default_factory=dict)
    lesson: str = ""
    primary_metric: str = ""
    primary_before: float | None = None
    primary_after: float | None = None
    commit_sha: str = ""


class RunStatus(str, Enum):
    running = "running"
    completed = "completed"
    stopped = "stopped"
    aborted = "aborted"


class RunState(BaseModel):
    run_id: str
    status: RunStatus
    branch: str
    total_experiments: int = 0
    best_experiment: ExperimentRecord | None = None
    best_metrics: dict[str, float] = Field(default_factory=dict)
    iterations_remaining: int | None = None
    stall_count: int = 0
    total_cost_usd: float = 0.0
