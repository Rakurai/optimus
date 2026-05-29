from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class FailureAnalysis(BaseModel):
    diagnosis: str
    repair_target: Literal["repair", "revise"]
    repair_direction: str | None = None  # populated when repair_target == "repair"
    revise_direction: str | None = None  # populated when repair_target == "revise"


class SuccessAnalysis(BaseModel):
    lesson: str
    success_summary: str


class ExperimentPlan(BaseModel):
    hypothesis: str
    target_surfaces: list[str] = Field(default_factory=list)
    change_strategy: str = ""
    expected_impact: str = ""
    stop_recommendation: bool = False
    stop_reason: str | None = None


class CommitEnvelope(BaseModel):
    outcome: Literal["success", "revise"]
    primary_metric: str
    primary_after: float | None
    aggregate_metrics: dict[str, float] = Field(default_factory=dict)
    success_summary: str | None = None  # populated when outcome == "success"
    failure_diagnosis: str | None = None  # populated when outcome == "revise"


class PatchResult(BaseModel):
    files_written: list[str] = Field(default_factory=list)
    change_description: str = ""


class Lesson(BaseModel):
    title: str
    body: str


class FailedDirection(BaseModel):
    title: str
    body: str
    reason: str = ""


class MemoryUpdate(BaseModel):
    lessons: list[Lesson] = Field(default_factory=list)
    failed_directions: list[FailedDirection] = Field(default_factory=list)
