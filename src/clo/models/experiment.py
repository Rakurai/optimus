from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from clo.models.abandon_envelope import AbandonedEnvelope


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
    output_subpath: str = ""
    schema_version: int | None = None


class RunStatus(StrEnum):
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
