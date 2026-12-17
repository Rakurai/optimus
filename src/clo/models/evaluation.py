from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

ConstraintStatus = Literal["passed", "failed", "unverified"]
"""A required constraint's verdict. Only ``passed`` satisfies it."""

ConstraintName = Annotated[str, StringConstraints(pattern=r"^[\w.\-]+$")]
"""A constraint name: a non-empty identifier with no whitespace or ``=``."""

EvidenceRef = Annotated[str, StringConstraints(pattern=r"^\S(?:[^\r\n]*\S)?$")]
"""An opaque reference to evidence: one non-empty line with no surrounding whitespace."""


def is_feasible(constraints: dict[str, ConstraintStatus]) -> bool:
    """True when every constraint passed; a result with no constraints is feasible."""
    return all(status == "passed" for status in constraints.values())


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
    constraints: dict[ConstraintName, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: EvidenceRef | None = None
    evaluator_version: str | None = None
    details: dict[str, object] | None = None
    # details convention — evaluators may populate:
    #   "per_case":  list[CaseResult]  — per-document/test-case breakdown
    #   "per_field": list[FieldScore]  — per-field precision/recall/F1

    @property
    def feasible(self) -> bool:
        """True when every required constraint passed (see :func:`is_feasible`)."""
        return is_feasible(self.constraints)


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
    (e.g. ``_eval_result``). Typing may strengthen once a second
    adapter exists and a real cross-adapter contract emerges."""


class ExecutionConfig(BaseModel):
    """Per-execution configuration handed to ``adapter.run``.

    Identity is supplied, never inferred from paths. ``project_dir`` is the original project
    even though the platform runs in a candidate worktree (the ``plugin_dir`` argument). In an
    optimization run ``run_id``, ``experiment_id`` (``baseline`` for the baseline measurement),
    ``attempt_id`` and ``experiment_dir`` are set: the run and experiment keep their identity
    across corrections and repairs, and each actual execution has its own ``attempt_id``. A
    standalone evaluation leaves all four and ``output_dir`` unset.

    Path semantics:

    - ``experiment_dir`` is **project-rooted and stable** for the experiment
      (``<project>/clo/output/<run-id>/<experiment-id>/``) and survives worktree teardown.
    - ``output_dir`` is the location Optimus assigned to this execution, below
      ``experiment_dir`` (the baseline's is ``experiment_dir`` itself). It does not exist
      when handed over: the adapter claims it exclusively and MUST refuse, never overwrite, a
      location that is already taken. It is independent of ``EvaluationResult.evidence_ref``.
    - ``policy_path`` is a copy of the selected policy made for this execution alone.
    - ``trace_dir`` is **worktree-scoped and intentionally ephemeral**
      (lives inside ``.clo-worktrees/<iter-id>/``). It is torn down with
      the worktree at iteration end. This is a feature: raw, pre-scrubber
      forensic content auto-destructs, leaving only the scrubbed insights
      that adapters chose to surface in the commit envelope.

    Invariant: commits carry insights, not logs. Adapters MUST NOT stuff
    raw stdout/stderr or trace content into agent outputs that reach the
    durable commit envelope.
    """

    project_dir: Path
    policy_path: Path
    trace_dir: Path
    run_id: str | None = None
    experiment_id: str | None = None
    attempt_id: str | None = None
    experiment_dir: Path | None = None
    output_dir: Path | None = None
    timeout_seconds: int | None = None
    env: dict[str, str] = Field(default_factory=dict)
