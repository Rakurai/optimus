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


class EvaluationResult(BaseModel):
    aggregate_metrics: dict[str, float]
    constraints: dict[ConstraintName, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: EvidenceRef | None = None
    evaluator_version: str | None = None
    details: dict[str, object] | None = None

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
    Typing may strengthen once a second adapter exists and a real cross-adapter contract
    emerges."""


class ExecutionConfig(BaseModel):
    """The context of one actual execution, handed to ``adapter.run`` and ``adapter.evaluate``.

    Identity (``run_id``, ``experiment_id``, ``attempt_id``) is set for every optimization
    execution, the baseline included, and ``None`` standalone. A run and an experiment are stable
    across repairs; every execution of an experiment gets its own attempt.

    Path semantics:

    - ``project_dir`` is the original project the run belongs to; ``plugin_dir`` (the argument of
      ``run``) is the checkout the execution measures.
    - ``policy_path`` is the selected working policy of the run.
    - ``experiment_dir`` is **plugin-rooted and stable** across attempts and across restart
      (``<project>/clo/output/<run-id>/<experiment-id>/``), and survives checkout removal.
    - ``output_dir`` is the fresh leaf of this attempt inside ``experiment_dir``. The platform
      claims it (see :func:`~clo.adapters.base_adapter.claim_output_leaf`); a second claim is
      refused. ``None`` standalone, where the runner chooses where its media goes.
    - ``trace_dir`` is **worktree-scoped and intentionally ephemeral** (lives inside
      ``.clo-worktrees/<iter-id>/``). It is torn down with the worktree at iteration end.

    ``env`` is what the runner receives and ``evaluator_env`` what the evaluator receives: the
    values each declared, nothing the other declared.

    Commits carry insights, not logs: raw stdout/stderr and trace content never reach a commit.
    """

    policy_path: Path
    trace_dir: Path
    project_dir: Path | None = None
    run_id: str | None = None
    experiment_id: str | None = None
    attempt_id: str | None = None
    experiment_dir: Path | None = None
    output_dir: Path | None = None
    env: dict[str, str] = Field(default_factory=dict)
    evaluator_env: dict[str, str] = Field(default_factory=dict)
