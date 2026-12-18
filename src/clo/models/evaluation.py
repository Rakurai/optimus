from __future__ import annotations

import math
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from clo.models.domain import DomainContext, ExecutionFacts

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


MetricProblem = Literal["malformed", "nonfinite"]
"""Why a reported metric is not a usable number."""


def _metric_problem(value: object) -> MetricProblem | None:
    """``None`` for a finite real number; a bool or a numeric-looking string is malformed."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "malformed"
    try:
        return None if math.isfinite(value) else "nonfinite"
    except OverflowError:
        return "nonfinite"


class EvaluationResult(BaseModel):
    """What an evaluator reports for one execution.

    ``aggregate_metrics`` holds the usable metrics: finite real numbers, zero included. A reported
    value that is not one is kept out of it and named in ``unusable_metrics``, whether it arrives
    from an evaluator's JSON or from a Python adapter, so one bad metric neither hides the others
    nor passes as a number. A response that is not an object with an ``aggregate_metrics`` object
    is invalid as a whole.

    ``judgment="unjudged"`` is the explicit signal that the output is media with no score; it
    carries no metrics and names its media in ``evidence_ref``. An empty ``aggregate_metrics``
    without it says nothing.
    """

    aggregate_metrics: dict[str, float]
    unusable_metrics: dict[str, MetricProblem] = Field(default_factory=dict)
    judgment: Literal["unjudged"] | None = None
    constraints: dict[ConstraintName, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: EvidenceRef | None = None
    evaluator_version: str | None = None
    details: dict[str, object] | None = None

    @model_validator(mode="before")
    @classmethod
    def _separate_unusable_metrics(cls, data: object) -> object:
        if not isinstance(data, dict) or not isinstance(data.get("aggregate_metrics"), dict):
            return data
        usable: dict[str, object] = {}
        unusable: dict[str, MetricProblem] = dict(data.get("unusable_metrics") or {})
        for name, value in data["aggregate_metrics"].items():
            problem = _metric_problem(value)
            if problem is None:
                usable[name] = value
            else:
                unusable[name] = problem
        return {**data, "aggregate_metrics": usable, "unusable_metrics": unusable}

    @model_validator(mode="after")
    def _unjudged_is_media_alone(self) -> EvaluationResult:
        if self.judgment == "unjudged" and (
            self.aggregate_metrics or self.unusable_metrics or self.evidence_ref is None
        ):
            raise ValueError("an unjudged result carries its media and no metrics")
        return self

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
    execution: ExecutionFacts | None = None
    """The platform's typed account of a domain execution: outcome, actual settings, realized
    seeds, submission receipts and output slots. ``None`` for a platform that reports none."""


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

    ``domain`` is what the caller approved for a domain execution (selected base, approved
    bindings, targets, planned settings and seed, prepared facts and work limits), ``None`` when
    the caller approved none.

    ``env`` is what the recipient of this context receives: the values it declared, nothing another
    recipient declared. The runner's context and the evaluator's are separate copies.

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
    domain: DomainContext | None = None
    env: dict[str, str] = Field(default_factory=dict)
