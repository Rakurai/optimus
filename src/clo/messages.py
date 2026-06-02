"""Message types for the CLO optimization workflow.

These dataclasses flow between executors as typed messages.
IterationInput is the entry point; intermediate messages carry only stage-specific data.
Constant-for-the-iteration state is stored in WorkflowContext via IterationContext.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from clo.models.abandon_envelope import AbandonedEnvelope
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    MemoryUpdate,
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
    lessons: str = ""
    failed_directions: str = ""
    run_id: str = ""
    experiment_id: str = ""
    baseline_ref: str = ""
    output_dir: Path | None = None
    repair_attempts: int = 0  # tracks in-iteration repair loop count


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
    lessons: str
    failed_directions: str
    run_id: str
    experiment_id: str
    baseline_ref: str
    output_dir: Path | None
    repair_attempts: int = 0


def store_iteration_context(
    ctx: WorkflowContext[Any, Any], msg: IterationInput
) -> IterationContext:
    iteration_ctx = IterationContext(
        repo_path=msg.repo_path,
        worktree_path=msg.worktree_path,
        manifest=msg.manifest,
        policy=msg.policy,
        adapter=msg.adapter,
        history=list(msg.history),
        best_metrics=dict(msg.best_metrics),
        baseline_eval=msg.baseline_eval,
        lessons=msg.lessons,
        failed_directions=msg.failed_directions,
        run_id=msg.run_id,
        experiment_id=msg.experiment_id,
        baseline_ref=msg.baseline_ref,
        output_dir=msg.output_dir,
        repair_attempts=msg.repair_attempts,
    )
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


@dataclass(frozen=True)
class AbandonSignal:
    """Routes a burnout/abandon condition straight to the memory summarizer.

    Emitted by the proposer Role's Check stage at burnout (PRD #16 Slice 4),
    by the failure_evaluator at the repair cap, and by an LLM role when it
    returns no parseable output. The discriminated-union ``envelope`` is the
    single source of truth for *why* the iteration was abandoned — its
    ``reason`` literal drives the ``CLO-Abandoned`` trailer, the prompt
    template, and the memory marker title. There is no parallel free-prose
    ``reason``/``diagnosis`` to drift away from it.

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


@dataclass
class IterationOutput:
    """Workflow → run-loop iteration result.

    Models the ``IterationOutcome`` discriminated union from the PRD:

    * ``kind="committed"`` carries an ``experiment_record``.
    * ``kind="abandoned"`` carries an ``abandon_envelope`` — the typed
      payload whose ``reason`` literal is the on-disk discriminator. The
      run-loop derives the ``CLO-Abandoned`` trailer and progress text from
      ``abandon_envelope.reason``; there is no separate prose ``reason`` /
      ``diagnosis`` field to keep in sync.

    Both kinds may carry a ``memory_update``.
    """

    experiment_record: ExperimentRecord | None = None
    memory_update: MemoryUpdate | None = None
    stop_recommendation: bool = False
    stop_reason: str = ""
    kind: str = "committed"  # "committed" | "abandoned"
    abandon_envelope: AbandonedEnvelope | None = None
