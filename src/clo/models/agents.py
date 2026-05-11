from __future__ import annotations

from pydantic import BaseModel, Field


class FailureAnalysis(BaseModel):
    root_causes: list[str] = Field(default_factory=list)
    failure_modes: list[str] = Field(default_factory=list)
    metric_analysis: str = ""
    recommendations: list[str] = Field(default_factory=list)


class ExperimentPlan(BaseModel):
    hypothesis: str
    target_surfaces: list[str] = Field(default_factory=list)
    change_strategy: str = ""
    expected_impact: str = ""
    stop_recommendation: bool = False
    stop_reason: str | None = None


class PatchResult(BaseModel):
    files_written: list[str] = Field(default_factory=list)
    change_description: str = ""


class SanityRepairResult(BaseModel):
    files_modified: list[str] = Field(default_factory=list)
    repair_description: str = ""
    confident: bool = True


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
