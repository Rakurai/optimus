"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  failure_analyst -> experiment_planner -> patch_proposer -> evaluator -> memory_summarizer

The first executor stores IterationContext in WorkflowContext state.
Downstream executors retrieve it via get_iteration_context().
Currently uses deterministic logic. Executors will call create_*_agent()
with real LLM clients when agent integration is implemented (ADR-0003).
"""

from __future__ import annotations

from typing import cast

from agent_framework import WorkflowContext, executor

from clo.adapters.base import RuntimeAdapter
from clo.models.agents import (
    ExperimentPlan,
    FailedDirection,
    FailureAnalysis,
    Lesson,
    MemoryUpdate,
    PatchResult,
)
from clo.models.evaluation import EvaluationResult, ExecutionConfig
from clo.models.experiment import ExperimentRecord

from .messages import (
    AnalysisResult,
    EvalOutput,
    IterationInput,
    IterationOutput,
    PatchOutput,
    PlanResult,
    get_iteration_context,
    store_iteration_context,
)


@executor(id="failure_analyst")
async def failure_analyst_executor(
    msg: IterationInput, ctx: WorkflowContext[AnalysisResult]
) -> None:
    store_iteration_context(ctx, msg)

    analysis = FailureAnalysis(
        root_causes=["Primary metric underperforming baseline"],
        failure_modes=["Low recall on structured data"],
        metric_analysis="Primary metric shows room for improvement.",
        recommendations=["Improve prompt specificity for table extraction"],
    )
    await ctx.send_message(AnalysisResult(failure_analysis=analysis))


@executor(id="experiment_planner")
async def experiment_planner_executor(
    _msg: AnalysisResult, ctx: WorkflowContext[PlanResult]
) -> None:
    plan = ExperimentPlan(
        hypothesis="Improve prompt with explicit table structure instructions",
        target_surfaces=["prompt.main"],
        change_strategy="Add row/column preservation directives to the main prompt",
        expected_impact="field_f1 +0.03",
    )
    await ctx.send_message(
        PlanResult(
            experiment_plan=plan,
            stop_recommendation=plan.stop_recommendation,
            stop_reason=plan.stop_reason or "",
        )
    )


@executor(id="patch_proposer")
async def patch_proposer_executor(msg: PlanResult, ctx: WorkflowContext[PatchOutput]) -> None:
    if msg.stop_recommendation:
        await ctx.send_message(PatchOutput(validation_failure=["stop_recommended"]))
        return

    iteration_ctx = get_iteration_context(ctx)
    plan = msg.experiment_plan

    files_written: list[str] = []
    for entry in iteration_ctx.manifest.surface:
        if entry.id in plan.target_surfaces:
            target = iteration_ctx.worktree_path / entry.path
            if not entry.directory:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"# Improved: {plan.hypothesis}\nOptimized content.\n")
                files_written.append(entry.path)

    patch_result = PatchResult(
        files_written=files_written,
        change_description=f"Mock patch for: {plan.hypothesis}",
    )
    await ctx.send_message(PatchOutput(patch_result=patch_result))


@executor(id="evaluator")
async def evaluator_executor(msg: PatchOutput, ctx: WorkflowContext[EvalOutput]) -> None:
    if msg.validation_failure or msg.patch_result is None:
        await ctx.send_message(
            EvalOutput(
                evaluation_result=EvaluationResult(aggregate_metrics={}, passed=False),
                patch_result=msg.patch_result,
            )
        )
        return

    iteration_ctx = get_iteration_context(ctx)
    adapter = cast(RuntimeAdapter, iteration_ctx.adapter)
    exec_config = ExecutionConfig(
        policy_path=iteration_ctx.worktree_path / "clo" / "policy.yaml",
        trace_dir=iteration_ctx.worktree_path / "clo" / "traces",
        env={},
    )
    eval_result = adapter.run_and_evaluate(
        iteration_ctx.worktree_path, iteration_ctx.manifest, exec_config
    )

    await ctx.send_message(
        EvalOutput(
            evaluation_result=eval_result,
            patch_result=msg.patch_result,
        )
    )


@executor(id="memory_summarizer")
async def memory_summarizer_executor(
    msg: EvalOutput, ctx: WorkflowContext[None, IterationOutput]
) -> None:
    iteration_ctx = get_iteration_context(ctx)
    eval_result = msg.evaluation_result

    if not msg.patch_result:
        await ctx.yield_output(IterationOutput(stop_recommendation=True, stop_reason="No patch"))
        return

    primary_metric = iteration_ctx.policy.objective.primary_metric
    primary_before = iteration_ctx.best_metrics.get(
        primary_metric
    ) or iteration_ctx.baseline_eval.aggregate_metrics.get(primary_metric)
    primary_after = eval_result.aggregate_metrics.get(primary_metric)

    direction = iteration_ctx.policy.objective.direction.value
    passed = eval_result.passed and _is_improvement(primary_before, primary_after, direction)

    record = ExperimentRecord(
        run_id=iteration_ctx.run_id,
        experiment_id=iteration_ctx.experiment_id,
        passed=passed,
        hypothesis=msg.patch_result.change_description,
        change_description=msg.patch_result.change_description,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        metrics_before=iteration_ctx.baseline_eval.aggregate_metrics,
        metrics_after=eval_result.aggregate_metrics,
    )

    lessons: list[Lesson] = []
    failed_directions: list[FailedDirection] = []

    if passed:
        lessons.append(
            Lesson(
                title=f"Successful: {record.hypothesis[:50]}",
                body=record.lesson or "This approach worked.",
            )
        )
    else:
        failed_directions.append(
            FailedDirection(
                title=f"Failed: {record.hypothesis[:50]}",
                body=record.change_description,
                reason="Execution failure",
            )
        )

    mem_update = MemoryUpdate(lessons=lessons, failed_directions=failed_directions)

    await ctx.yield_output(
        IterationOutput(
            experiment_record=record,
            memory_update=mem_update,
        )
    )


def _is_improvement(before: float | None, after: float | None, direction: str) -> bool:
    if before is None or after is None:
        return False
    if direction == "maximize":
        return after > before
    return after < before
