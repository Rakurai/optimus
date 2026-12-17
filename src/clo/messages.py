"""Message types for the CLO optimization loop.

``IterationInput`` is the run loop's per-iteration input, ``IterationContext`` its frozen
projection handed to observers, and the three terminals (``SuccessEvalOutput``,
``FailureEvalOutput``, ``AbandonSignal``) are what an iteration ends in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from clo.models.abandon_envelope import AbandonedEnvelope
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    ProposerResult,
    SuccessAnalysis,
)
from clo.models.evaluation import EvaluationResult, RunnerOutput
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@dataclass
class IterationInput:
    """The run loop's input to one iteration."""

    repo_path: Path
    worktree_path: Path
    manifest: Manifest
    policy: Policy
    adapter: object  # PlatformAdapter — stored as object to avoid dataclass issues with Protocol
    history: list[ExperimentRecord] = field(default_factory=list)
    best_metrics: dict[str, float] = field(default_factory=dict)
    baseline_eval: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={})
    )
    run_id: str = ""
    experiment_id: str = ""
    baseline_ref: str = ""
    experiment_dir: Path | None = None
    repair_attempts: int = 0  # tracks in-iteration repair loop count
    prior_terminal: IterationTerminal | None = None


@dataclass(frozen=True)
class IterationContext:
    """Constant-for-the-iteration state, handed to each :class:`IterationObserver`."""

    repo_path: Path
    worktree_path: Path
    manifest: Manifest
    policy: Policy
    adapter: object  # PlatformAdapter
    history: list[ExperimentRecord]
    best_metrics: dict[str, float]
    baseline_eval: EvaluationResult
    run_id: str
    experiment_id: str
    baseline_ref: str
    experiment_dir: Path | None
    repair_attempts: int = 0
    prior_terminal: IterationTerminal | None = None


def iteration_context_from_input(msg: IterationInput) -> IterationContext:
    """Project an :class:`IterationInput` into the frozen per-iteration context.

    Pure function, no I/O. The run loop uses it to hand an ``IterationContext`` to
    ``IterationObserver``s after a commit.
    """
    return IterationContext(
        repo_path=msg.repo_path,
        worktree_path=msg.worktree_path,
        manifest=msg.manifest,
        policy=msg.policy,
        adapter=msg.adapter,
        history=list(msg.history),
        best_metrics=dict(msg.best_metrics),
        baseline_eval=msg.baseline_eval,
        run_id=msg.run_id,
        experiment_id=msg.experiment_id,
        baseline_ref=msg.baseline_ref,
        experiment_dir=msg.experiment_dir,
        repair_attempts=msg.repair_attempts,
        prior_terminal=msg.prior_terminal,
    )


@dataclass
class SuccessEvalOutput:
    """Terminal of an iteration whose run produced a scored, comparable result.

    Carries ``plan`` so the run loop builds the experiment record from the terminal
    directly. The default is a placeholder so tests constructing this dataclass need not
    plumb a hypothesis they don't care about.
    """

    success_analysis: SuccessAnalysis
    proposer_result: ProposerResult | None = None
    evaluation_result: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={})
    )
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))
    surface_tree: str | None = None
    attempt_id: str | None = None
    """The execution that supplied ``evaluation_result``; its output lies below the experiment's."""


@dataclass(frozen=True)
class AbandonSignal:
    """Routes a burnout/abandon condition straight to the run loop as a terminal.

    Emitted when the conversation cannot produce an acceptable candidate (Check burnout,
    repair cap, a missing or malformed reply). The discriminated-union ``envelope`` is the
    single source of truth for *why* the iteration was abandoned — its ``reason`` literal
    drives the ``CLO-Abandoned`` trailer. There is no parallel free-prose reason to drift
    away from it.

    ``plan`` rides on the terminal so the run loop can build the experiment record from it.
    """

    envelope: AbandonedEnvelope
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))


@dataclass
class FailureEvalOutput:
    """Terminal of an iteration whose run produced no comparable output (the ``revise`` path).

    Carries ``plan`` so the run loop builds the experiment record from this terminal
    directly. The default placeholder lets tests construct the dataclass without plumbing a
    hypothesis they don't care about.
    """

    failure_analysis: FailureAnalysis
    proposer_result: ProposerResult | None = None
    runner_output: RunnerOutput = field(default_factory=RunnerOutput)
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))


# The terminal types. An iteration ends in exactly one of them; the run loop owns record
# construction, prior-terminal threading and commit. Each carries ``plan: ExperimentPlan``.
IterationTerminal = SuccessEvalOutput | FailureEvalOutput | AbandonSignal


@dataclass(frozen=True)
class IterationCommitted:
    """Post-commit event handed to each :class:`IterationObserver` (PRD #50 F1).

    Fired synchronously by the run loop after an iteration's commit lands
    (both the experiment and the abandoned path), before the next
    ``IterationInput`` is built. Carries everything a downstream consumer
    (the future meta-layer KG updater) needs to record the iteration's
    evidence without re-querying git: the commit SHA, the parsed
    :class:`ExperimentRecord` (with ``commit_sha`` / ``output_subpath``
    stamped), the ``terminal`` that produced it, and the frozen
    :class:`IterationContext`.

    Consume the iteration's evidence from the commit (``commit_ref`` /
    ``record``), never from ``context.worktree_path``: the commit always
    lands *after* the iteration worktree is torn down, so that path no
    longer exists by the time this event fires. The committed artifacts
    live under ``record.output_subpath`` within ``context.repo_path``.

    The seam lives on ``optimize()``, not on ``PlatformAdapter`` — observer
    injection is a meta-level orchestration concern, not a platform one.
    """

    commit_ref: str
    record: ExperimentRecord
    terminal: IterationTerminal
    context: IterationContext


@runtime_checkable
class IterationObserver(Protocol):
    """Synchronous post-commit hook (PRD #50 F1).

    The run loop fires :meth:`on_iteration_committed` for each registered
    observer, in order, after every commit and before the next iteration
    begins. The contract is intentionally synchronous and void-returning:
    the future KG updater must have fresh evidence available before the
    next iteration. An observer that raises halts the chain with a typed
    payload on ``RunResult.halt`` — the loop cannot usefully proceed with stale
    meta-layer state.
    """

    def on_iteration_committed(self, event: IterationCommitted) -> None: ...
