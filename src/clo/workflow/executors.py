"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  failure_analyst → experiment_planner → patch_proposer → evaluator → memory_summarizer

Currently uses deterministic logic. In Phase 5, executors will call
create_*_agent() with real LLM clients.
"""

from __future__ import annotations

from agent_framework import WorkflowContext, executor

from clo.adapters.cli_process import CLIProcessAdapter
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
)


@executor(id="failure_analyst")
async def failure_analyst_executor(
    msg: IterationInput, ctx: WorkflowContext[AnalysisResult]
) -> None:
    analysis = FailureAnalysis(
        root_causes=["Primary metric underperforming baseline"],
        failure_modes=["Low recall on structured data"],
        metric_analysis="Primary metric shows room for improvement.",
        recommendations=["Improve prompt specificity for table extraction"],
    )
    await ctx.send_message(AnalysisResult(failure_analysis=analysis, input=msg))


@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: AnalysisResult, ctx: WorkflowContext[PlanResult]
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
            input=msg.input,
        )
    )


@executor(id="patch_proposer")
async def patch_proposer_executor(msg: PlanResult, ctx: WorkflowContext[PatchOutput]) -> None:
    if msg.stop_recommendation:
        await ctx.send_message(
            PatchOutput(
                validation_failure=["stop_recommended"],
                input=msg.input,
            )
        )
        return

    inp = msg.input
    plan = msg.experiment_plan

    files_written: list[str] = []
    for entry in inp.manifest.surface:
        if entry.id in plan.target_surfaces:
            target = inp.worktree_path / entry.path
            if not entry.directory:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"# Improved: {plan.hypothesis}\nOptimized content.\n")
                files_written.append(entry.path)

    patch_result = PatchResult(
        files_written=files_written,
        change_description=f"Mock patch for: {plan.hypothesis}",
    )
    await ctx.send_message(PatchOutput(patch_result=patch_result, input=inp))


@executor(id="evaluator")
async def evaluator_executor(msg: PatchOutput, ctx: WorkflowContext[EvalOutput]) -> None:
    if msg.validation_failure or msg.patch_result is None:
        await ctx.send_message(
            EvalOutput(
                evaluation_result=EvaluationResult(aggregate_metrics={}, passed=False),
                patch_result=msg.patch_result,
                input=msg.input,
            )
        )
        return

    inp = msg.input
    adapter = CLIProcessAdapter()
    exec_config = ExecutionConfig(
        policy_path=inp.worktree_path / "clo" / "policy.yaml",
        trace_dir=inp.worktree_path / "clo" / "traces",
        env={},
    )
    eval_result = adapter.run_and_evaluate(inp.worktree_path, inp.manifest, exec_config)

    await ctx.send_message(
        EvalOutput(
            evaluation_result=eval_result,
            patch_result=msg.patch_result,
            input=inp,
        )
    )


@executor(id="memory_summarizer")
async def memory_summarizer_executor(
    msg: EvalOutput, ctx: WorkflowContext[None, IterationOutput]
) -> None:
    inp = msg.input
    eval_result = msg.evaluation_result

    if not msg.patch_result:
        await ctx.yield_output(IterationOutput(stop_recommendation=True, stop_reason="No patch"))
        return

    primary_metric = inp.policy.objective.primary_metric
    primary_before = inp.best_metrics.get(
        primary_metric
    ) or inp.baseline_eval.aggregate_metrics.get(primary_metric)
    primary_after = eval_result.aggregate_metrics.get(primary_metric)

    direction = inp.policy.objective.direction.value
    passed = eval_result.passed and _is_improvement(primary_before, primary_after, direction)

    record = ExperimentRecord(
        run_id=inp.run_id,
        experiment_id=inp.experiment_id,
        passed=passed,
        hypothesis=msg.patch_result.change_description,
        change_description=msg.patch_result.change_description,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        metrics_before=inp.baseline_eval.aggregate_metrics,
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
