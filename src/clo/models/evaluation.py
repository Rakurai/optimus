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
    evaluator_version: str | None = None
    details: dict[str, object] | None = None
    # details convention — evaluators may populate:
    #   "per_case":  list[CaseResult]  — per-document/test-case breakdown
    #   "per_field": list[FieldScore]  — per-field precision/recall/F1


class RunnerOutput(BaseModel):
    """Result of a single platform-adapter execution.

    The runner — not the evaluator — owns trace capture for the execution
    window: it is the only component holding a live handle on the executing
    process. ``stdout`` / ``stderr`` distinguish three states:

    - ``None`` — the platform cannot capture this stream (e.g. a remote
      server that exposes no logs API). Downstream agents should treat
      silence as "no evidence available," not "process was silent."
    - ``""`` — captured; the process produced no output on this stream.
    - any string — captured trace text.

    Adapters whose underlying execution genuinely cannot expose logs
    return ``None``; adapters that exec a subprocess (the common case)
    return strings.
    """

    exit_code: int = 0
    stdout: str | None = None
    stderr: str | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)


class ExecutionConfig(BaseModel):
    policy_path: Path
    trace_dir: Path
    output_dir: Path | None = None
    timeout_seconds: int | None = None
    env: dict[str, str] = Field(default_factory=dict)
