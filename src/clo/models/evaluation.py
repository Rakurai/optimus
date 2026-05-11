from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


class ValidationError(BaseModel):
    path: str = ""
    message: str
    category: str = "general"


class EvaluationResult(BaseModel):
    aggregate_metrics: dict[str, float]
    passed: bool
    evaluator_version: str | None = None
    failure_summary: str | None = None
    failure_modes: list[str] | None = None
    details: dict[str, object] | None = None


class ExecutionConfig(BaseModel):
    policy_path: Path
    trace_dir: Path
    timeout_seconds: int | None = None
    env: dict[str, str] = Field(default_factory=dict)
