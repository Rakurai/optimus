"""Message types for the CLO optimization workflow.

These dataclasses flow between executors as typed messages.
IterationInput is the entry point; intermediate messages carry only stage-specific data.
Constant-for-the-iteration state is stored in WorkflowContext via IterationContext.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable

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

if TYPE_CHECKING:
    from agent_framework import WorkflowContext


ITERATION_CTX_KEY = "iteration_ctx"


@dataclass
class IterationInput:
    """Entry message from outer loop into the workflow graph."""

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
    output_dir: Path | None = None
    repair_attempts: int = 0  # tracks in-iteration repair loop count
    prior_terminal: IterationTerminal | None = None


@dataclass(frozen=True)
class IterationContext:
    """Constant-for-the-iteration state, stored in WorkflowContext.

    The first executor stores this via store_iteration_context().
    Downstream executors retrieve it via get_iteration_context().
    """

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
    output_dir: Path | None
    repair_attempts: int = 0
    prior_terminal: IterationTerminal | None = None


def iteration_context_from_input(msg: IterationInput) -> IterationContext:
    """Project an :class:`IterationInput` into the frozen per-iteration context.

    Pure function — no ``WorkflowContext``, no I/O. Used both by
    :func:`store_iteration_context` (workflow-side, stashes into the state
    bag) and by the run loop, which needs an ``IterationContext`` to hand
    to ``IterationObserver``s after a commit without reaching into
    workflow state.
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
        output_dir=msg.output_dir,
        repair_attempts=msg.repair_attempts,
        prior_terminal=msg.prior_terminal,
    )


def store_iteration_context(
    ctx: WorkflowContext[Any, Any], msg: IterationInput
) -> IterationContext:
    iteration_ctx = iteration_context_from_input(msg)
    ctx.set_state(ITERATION_CTX_KEY, iteration_ctx)
    return iteration_ctx


def get_iteration_context(ctx: WorkflowContext[Any, Any]) -> IterationContext:
    return cast(IterationContext, ctx.get_state(ITERATION_CTX_KEY))


@dataclass
class AnalysisResult:
    failure_analysis: FailureAnalysis


@dataclass
class SuccessEvalOutput:
    """Output of success_evaluator_executor.

    Carries ``plan`` so the run loop can build the experiment record from
    the terminal directly without a state-bag round-trip (per PRD #42 /
    ADR-0010, the run loop owns record construction). The default is a
    placeholder so unrelated tests constructing this dataclass need not
    plumb a hypothesis they don't care about.
    """

    success_analysis: SuccessAnalysis
    proposer_result: ProposerResult | None = None
    evaluation_result: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={})
    )
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))
    surface_tree: str | None = None


@dataclass(frozen=True)
class AbandonSignal:
    """Routes a burnout/abandon condition straight to the run loop as a terminal.

    Emitted by the proposer Role's Check stage at burnout (PRD #16 Slice 4),
    by the failure_evaluator at the repair cap, and by an LLM role when it
    returns no parseable output. The discriminated-union ``envelope`` is the
    single source of truth for *why* the iteration was abandoned — its
    ``reason`` literal drives the ``CLO-Abandoned`` trailer and the prompt
    template. There is no parallel free-prose ``reason``/``diagnosis`` to
    drift away from it.

    ``plan`` rides on the terminal so the run-loop terminal dispatch
    (ADR-0010) can build the experiment record without a state-bag
    round-trip. ``drive_role`` constructs ``AbandonSignal`` instances with
    the placeholder default; divergent executors enrich the field before
    emission via ``dataclasses.replace``.
    """

    envelope: AbandonedEnvelope
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))


@dataclass
class FailureEvalOutput:
    """Output of failure_evaluator_executor.

    Carries ``plan`` so the run-loop terminal dispatch (ADR-0010) can
    build the experiment record from this terminal directly without a
    state-bag round-trip. The default placeholder lets unrelated tests
    construct the dataclass without plumbing a hypothesis they don't
    care about.
    """

    failure_analysis: FailureAnalysis
    proposer_result: ProposerResult | None = None
    runner_output: RunnerOutput = field(default_factory=RunnerOutput)
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))


@dataclass
class PlanResult:
    """Edge from the experiment planner into ``patch_proposer_executor``.

    Carries the fresh-iteration experiment plan. The repair-loopback edge
    (``failure_evaluator → patch_proposer``) is a different message —
    :class:`RepairRequest` — so the proposer can dispatch on type rather
    than on the presence-or-absence of a ``failure_analysis`` field.
    """

    experiment_plan: ExperimentPlan
    stop_recommendation: bool = False
    stop_reason: str = ""


@dataclass
class RepairRequest:
    """Edge from the failure evaluator back into ``patch_proposer_executor``.

    The proposer consumes this on a repair attempt. The analyst's diagnosis
    + repair direction live on the typed ``failure_analysis`` field, and
    every prior round's repair direction lives on ``prior_repair_attempts`` —
    no state-bag handoff (PRD #16 Slice 3, ADR-0001 edges-carry-data).
    """

    experiment_plan: ExperimentPlan
    failure_analysis: FailureAnalysis
    prior_repair_attempts: list[str] = field(default_factory=list)


@dataclass
class ProposerOutput:
    """Output of the proposer Role — the patch is on disk and Check has passed.

    The proposer's Check stage is run inline within ``patch_proposer_executor``
    (PRD #16 Slice 4 — Role-with-Check loop). When this message is emitted, the
    in-loop bounded-retry budget passed without burnout; the runner can execute.
    On Check burnout the executor emits ``AbandonSignal`` carrying a
    ``ProposerCheckBurnoutPayload`` instead and ``ProposerOutput`` is never
    produced for that iteration.
    """

    proposer_result: ProposerResult | None = None
    validation_failure: list[str] = field(default_factory=list)


@dataclass
class RunOutput:
    """Output of the runner_executor: raw subprocess result."""

    runner_output: RunnerOutput = field(default_factory=RunnerOutput)
    proposer_result: ProposerResult | None = None
    # Set when the patch step failed — runner never ran.
    validation_failure: list[str] = field(default_factory=list)


@dataclass
class RouterOutput:
    """Output of result_router_executor: routes to success or failure path."""

    runner_output: RunnerOutput = field(default_factory=RunnerOutput)
    proposer_result: ProposerResult | None = None
    comparable: bool = False  # True → success path; False → failure path placeholder


@dataclass
class EvalOutput:
    """Edge from evaluation into ``success_evaluator``.

    Threads the planner's ``plan`` along the success path so the
    success evaluator's spec can build its prompt without state-bag
    access. The default placeholder lets tests construct this dataclass
    when the plan is irrelevant to the assertion.
    """

    evaluation_result: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={})
    )
    proposer_result: ProposerResult | None = None
    plan: ExperimentPlan = field(default_factory=lambda: ExperimentPlan(hypothesis="unknown"))
    surface_tree: str | None = None


# Workflow terminal types (ADR-0010). The workflow yields exactly one of
# these three messages from the executor that makes the final routing
# decision; the run loop owns record construction, prior-terminal
# threading, and commit. There is no convergence/merge node — each terminal carries
# ``plan: ExperimentPlan`` so the run-loop dispatch never reaches into
# workflow state.
IterationTerminal = SuccessEvalOutput | FailureEvalOutput | AbandonSignal


@dataclass(frozen=True)
class FailureEvalInput:
    """Carrier for the failure-evaluator's ``drive_role`` invocation.

    The Role's prompt needs three pieces — the router output, the plan,
    and the repair history — but only the router output crosses the
    workflow edge into ``failure_evaluator_executor``. The executor
    rehydrates the plan and history from its workflow-state slots, packs
    them into this dataclass, and hands the result to ``drive_role`` as
    ``msg``. Lives in :mod:`clo.messages` so the unified
    :func:`~clo.agents.prompts.build_dynamic_prompt` dispatcher can
    dispatch on its type without importing from ``workflow/``
    (layer-boundary rule: ``agents/`` may not import ``workflow/``).
    """

    router_output: RouterOutput
    plan: ExperimentPlan
    repair_history: list[str] = field(default_factory=list)


# Role-input message union. Every workflow Role consumes one of these
# messages from its inbound edge; the unified
# :meth:`PlatformAdapter.context_provider` hook receives this as ``msg``
# alongside the role identifier so adapters can dispatch on type.
RoleMessage = (
    IterationInput | PlanResult | RepairRequest | EvalOutput | RouterOutput | FailureEvalInput
)


@dataclass(frozen=True)
class IterationCommitted:
    """Post-commit event handed to each :class:`IterationObserver` (PRD #50 F1).

    Fired synchronously by the run loop after an iteration's commit lands
    (both the experiment and the abandoned path), before the next
    ``IterationInput`` is built. Carries everything a downstream consumer
    (the future meta-layer KG updater) needs to record the iteration's
    evidence without re-querying git: the commit SHA, the parsed
    :class:`ExperimentRecord` (with ``commit_sha`` / ``output_subpath``
    stamped), the workflow ``terminal`` that produced it, and the frozen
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
    the future KG updater must have fresh evidence available to the
    planner's tools before the next planning call. An observer that raises
    halts the chain with a typed payload on ``RunResult.halt`` — the
    planner cannot usefully proceed with stale meta-layer state.
    """

    def on_iteration_committed(self, event: IterationCommitted) -> None: ...
