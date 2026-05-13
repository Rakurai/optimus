"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  failure_analyst -> experiment_planner -> patch_proposer -> evaluator -> memory_summarizer

The first three executors create real LLM agents with per-iteration skills (ADR-0003, ADR-0004).
Tests mock at the LLM boundary by patching clo.llm.get_openai_client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from agent_framework import WorkflowContext, executor

if TYPE_CHECKING:
    from agent_framework import Skill

from clo.adapters.base import RuntimeAdapter
from clo.agents.experiment_planner import create_experiment_planner_agent
from clo.agents.failure_analyst import create_failure_analyst_agent
from clo.agents.patch_proposer import create_patch_proposer_agent
from clo.core.git_ops import experiment_branch_name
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
from clo.skills.history_explorer import build_history_explorer
from clo.skills.memory_reader import build_memory_reader
from clo.skills.patch_validator import build_patch_validator
from clo.skills.patch_writer import build_patch_writer
from clo.skills.surface_reader import build_surface_reader

from .messages import (
    AnalysisResult,
    EvalOutput,
    IterationContext,
    IterationInput,
    IterationOutput,
    PatchOutput,
    PlanResult,
    get_iteration_context,
    store_iteration_context,
)


def _build_analysis_skills(iteration_ctx: IterationContext) -> list[Skill]:
    branch = experiment_branch_name(iteration_ctx.run_id)
    return [
        build_history_explorer(
            branch=branch,
            repo_path=iteration_ctx.repo_path,
            policy=iteration_ctx.policy,
        ),
        build_memory_reader(repo_path=iteration_ctx.repo_path),
    ]


def _build_failure_analyst_prompt(iteration_ctx: IterationContext) -> str:
    parts = [
        f"Optimization objective: {iteration_ctx.policy.objective.primary_metric} "
        f"({iteration_ctx.policy.objective.direction.value})",
        f"\nBaseline metrics: {iteration_ctx.baseline_eval.aggregate_metrics}",
    ]

    if iteration_ctx.best_metrics:
        parts.append(f"Current best metrics: {iteration_ctx.best_metrics}")

    if iteration_ctx.history:
        last = iteration_ctx.history[-1]
        parts.append(
            f"\nLast experiment ({last.experiment_id}): "
            f"passed={last.passed}, "
            f"{last.primary_metric}: {last.primary_before} -> {last.primary_after}"
            f"\nHypothesis: {last.hypothesis}"
            f"\nChange: {last.change_description}"
        )
    else:
        parts.append("\nThis is the first experiment — no prior results to analyze.")

    parts.append(
        "\nUse your history-explorer and memory-reader skills to examine past experiments "
        "and lessons, then provide your analysis."
    )
    return "\n".join(parts)


def _build_experiment_planner_prompt(
    analysis: FailureAnalysis, iteration_ctx: IterationContext
) -> str:
    surface_desc = ", ".join(f"{e.id} ({e.kind}: {e.path})" for e in iteration_ctx.manifest.surface)
    parts = [
        f"Optimization objective: {iteration_ctx.policy.objective.primary_metric} "
        f"({iteration_ctx.policy.objective.direction.value})",
        f"\nAvailable surfaces: {surface_desc}",
        f"\nFailure analysis:",
        f"  Root causes: {analysis.root_causes}",
        f"  Failure modes: {analysis.failure_modes}",
        f"  Metric analysis: {analysis.metric_analysis}",
        f"  Recommendations: {analysis.recommendations}",
    ]

    if iteration_ctx.best_metrics:
        parts.append(f"\nCurrent best metrics: {iteration_ctx.best_metrics}")

    parts.append(
        "\nUse your history-explorer and memory-reader skills to review what has been "
        "tried before, then propose your experiment plan."
    )
    return "\n".join(parts)


def _build_patch_proposer_prompt(plan: ExperimentPlan) -> str:
    parts = [
        f"Experiment plan:",
        f"  Hypothesis: {plan.hypothesis}",
        f"  Target surfaces: {plan.target_surfaces}",
        f"  Change strategy: {plan.change_strategy}",
        f"  Expected impact: {plan.expected_impact}",
        "\nInstructions:",
        "1. Use surface-reader to read the current contents of target files",
        "2. Use patch-writer to write your changes",
        "3. Use patch-validator to check syntax and surface compliance",
        "4. If validation fails, fix the issues and re-validate",
        "5. Report what files you wrote and describe the changes",
    ]
    return "\n".join(parts)


@executor(id="failure_analyst")
async def failure_analyst_executor(
    msg: IterationInput, ctx: WorkflowContext[AnalysisResult]
) -> None:
    iteration_ctx = store_iteration_context(ctx, msg)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    agent = create_failure_analyst_agent(deployment, skills)
    prompt = _build_failure_analyst_prompt(iteration_ctx)

    response = await agent.run(prompt, options={"response_format": FailureAnalysis})
    analysis = response.value
    if analysis is None:
        analysis = FailureAnalysis(
            root_causes=["Unable to produce analysis"],
            metric_analysis="Analysis unavailable",
        )

    await ctx.send_message(AnalysisResult(failure_analysis=analysis))


@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: AnalysisResult, ctx: WorkflowContext[PlanResult]
) -> None:
    iteration_ctx = get_iteration_context(ctx)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    agent = create_experiment_planner_agent(deployment, skills)
    prompt = _build_experiment_planner_prompt(msg.failure_analysis, iteration_ctx)

    response = await agent.run(prompt, options={"response_format": ExperimentPlan})
    plan = response.value
    if plan is None:
        plan = ExperimentPlan(
            hypothesis="Unable to produce experiment plan",
            stop_recommendation=True,
            stop_reason="Planner could not generate a plan",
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

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = [
        build_surface_reader(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
        ),
        build_patch_writer(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
        ),
        build_patch_validator(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
            baseline_ref=iteration_ctx.baseline_ref,
        ),
    ]
    agent = create_patch_proposer_agent(deployment, skills)
    prompt = _build_patch_proposer_prompt(plan)

    response = await agent.run(prompt, options={"response_format": PatchResult})
    patch_result = response.value
    if patch_result is None:
        await ctx.send_message(PatchOutput(validation_failure=["agent_produced_no_output"]))
        return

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
