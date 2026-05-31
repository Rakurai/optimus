"""Message types for the CLO optimization workflow.

These dataclasses flow between executors as typed messages.
IterationInput is the entry point; intermediate messages carry only stage-specific data.
Constant-for-the-iteration state is stored in WorkflowContext via IterationContext.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel, Field

from clo.adapters.base import ProposerCheckObjection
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

    from clo.llm import CostTracker


ITERATION_CTX_KEY = "iteration_ctx"


class ValidatorReport(BaseModel):
    """Structured output of the proposer-critic agent.

    Slated for deletion in the Role-with-Check loop slice (PRD #16 Slice 4) —
    the critic switches to free-prose output. Kept through Slice 1 so the
    rename can land without touching call-site behavior.
    """

    objections: list[ProposerCheckObjection] = Field(default_factory=list)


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
    cost_tracker: CostTracker | None = None  # threaded through to record per-call token usage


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
    cost_tracker: CostTracker | None = None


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
        cost_tracker=msg.cost_tracker,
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
    """Output of success_evaluator_executor."""

    success_analysis: SuccessAnalysis
    proposer_result: ProposerResult | None = None
    evaluation_result: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={})
    )


@dataclass
class AbandonSignal:
    """Routes a burnout/abandon condition straight to the memory summarizer.

    Emitted by proposer-check burnout (validator_executor; renamed reason
    ``proposer_check_burnout`` after Slice 1), repair-burnout
    (failure_evaluator_executor at the cap), and analyst-malformed
    (failure_evaluator_executor when the LLM returns no parseable analysis).
    """

    reason: str  # "repair-burnout" | "proposer_check_burnout" | "analyst-malformed"
    diagnosis: str = ""
    proposer_result: ProposerResult | None = None


@dataclass
class FailureEvalOutput:
    """Output of failure_evaluator_executor."""

    failure_analysis: FailureAnalysis
    proposer_result: ProposerResult | None = None
    runner_output: RunnerOutput = field(default_factory=RunnerOutput)


@dataclass
class PlanResult:
    """Edge into ``patch_proposer_executor``.

    Carries the experiment plan from the planner. On the repair-loopback edge
    (``failure_evaluator → patch_proposer``), ``failure_analysis`` is populated
    with the analyst's diagnosis + repair direction; the proposer constructs
    its ``RepairContextProvider`` from this field rather than from a state slot
    (PRD #16 Slice 3).
    """

    experiment_plan: ExperimentPlan
    stop_recommendation: bool = False
    stop_reason: str = ""
    failure_analysis: FailureAnalysis | None = None


@dataclass
class PatchOutput:
    proposer_result: ProposerResult | None = None
    validation_failure: list[str] = field(default_factory=list)


@dataclass
class ValidatorOutput:
    """Output of validator_executor.

    `blocked` is True when the patch must go back to the proposer (mechanical
    pre-check failed or adversarial agent emitted a `high` objection). When
    `blocked` is False, the patch is forwarded to the runner. `nonblocking_objections`
    records medium/low severity findings on the iteration without halting.

    `burnout` is True when the proposer_check_retry_cap has been hit; the iteration
    should halt cleanly.
    """

    proposer_result: ProposerResult | None = None
    blocked: bool = False
    block_reason: str = ""
    nonblocking_objections: list[ProposerCheckObjection] = field(default_factory=list)
    burnout: bool = False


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
    evaluation_result: EvaluationResult = field(
        default_factory=lambda: EvaluationResult(aggregate_metrics={})
    )
    proposer_result: ProposerResult | None = None


@dataclass
class IterationOutput:
    """Workflow → run-loop iteration result.

    Models the `IterationOutcome` discriminated union from the PRD:
    `kind="committed"` carries an `experiment_record`; `kind="abandoned"`
    carries an `abandon_reason` (`repair-burnout`, `proposer_check_burnout`,
    `analyst-malformed`). Both kinds may carry a `memory_update`.
    """

    experiment_record: ExperimentRecord | None = None
    memory_update: MemoryUpdate | None = None
    stop_recommendation: bool = False
    stop_reason: str = ""
    kind: str = "committed"  # "committed" | "abandoned"
    abandon_reason: str = ""
    failure_diagnosis: str = ""
