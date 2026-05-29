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
    """Adapter-owned bag of opaque strings — paths (typically under
    ``ExecutionConfig.output_dir``) or JSON-encoded payloads. The producing
    adapter is the only consumer; optimus core does not interpret values.
    Keys prefixed with ``_`` are reserved for adapter-internal bookkeeping
    (e.g. legacy ``_eval_result``). Typing may strengthen once a second
    adapter exists and a real cross-adapter contract emerges."""


class ExecutionConfig(BaseModel):
    """Per-iteration execution configuration handed to ``adapter.run``.

    Path semantics:

    - ``output_dir`` is **plugin-rooted and chain-stable** across iterations
      (e.g. ``<plugin>/clo/output/<run-id>/<iter-id>/``). Adapters write
      heavy artifacts and any retained-across-iterations content here.
      Survives worktree teardown.
    - ``trace_dir`` is **worktree-scoped and intentionally ephemeral**
      (lives inside ``.clo-worktrees/<iter-id>/``). It is torn down with
      the worktree at iteration end. This is a feature: raw, pre-scrubber
      forensic content auto-destructs, leaving only the scrubbed insights
      that adapters chose to surface in the commit envelope.

    Invariant: commits carry insights, not logs. Adapters MUST NOT stuff
    raw stdout/stderr or trace content into agent outputs that reach the
    durable commit envelope (see ``PlatformAdapter.post_process``).
    """

    policy_path: Path
    trace_dir: Path
    output_dir: Path | None = None
    timeout_seconds: int | None = None
    env: dict[str, str] = Field(default_factory=dict)
