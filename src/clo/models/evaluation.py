from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


class ValidationError(BaseModel):
    path: str = ""
    message: str
    category: str = "general"


class CaseResult(BaseModel):
    """Per-test-case breakdown within EvaluationResult.details['per_case']."""

    case_id: str
    metrics: dict[str, float] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class FieldScore(BaseModel):
    """Per-field precision/recall/F1 within EvaluationResult.details['per_field']."""

    field: str
    precision: float
    recall: float
    f1: float


class EvaluationResult(BaseModel):
    aggregate_metrics: dict[str, float]
    passed: bool
    evaluator_version: str | None = None
    failure_summary: str | None = None
    failure_modes: list[str] | None = None
    details: dict[str, object] | None = None
    # details convention — evaluators may populate:
    #   "per_case":  list[CaseResult]  — per-document/test-case breakdown
    #   "per_field": list[FieldScore]  — per-field precision/recall/F1


class ExecutionConfig(BaseModel):
    policy_path: Path
    trace_dir: Path
    timeout_seconds: int | None = None
    env: dict[str, str] = Field(default_factory=dict)
