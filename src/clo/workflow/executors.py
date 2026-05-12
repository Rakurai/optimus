"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  failure_analyst → experiment_planner → patch_proposer → evaluator → memory_summarizer
"""

from __future__ import annotations

from agent_framework import WorkflowContext, executor

from clo.adapters.cli_process import CLIProcessAdapter
from clo.agents.experiment_planner import mock_plan_experiment
from clo.agents.failure_analyst import mock_analyze_failure
from clo.agents.memory_summarizer import mock_summarize_experiment
from clo.agents.patch_proposer import mock_propose_patch
from clo.core.validator import validate_candidate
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
    analysis = mock_analyze_failure(
        evaluation=msg.baseline_eval,
        baseline=msg.baseline_eval,
    )
    await ctx.send_message(AnalysisResult(failure_analysis=analysis, input=msg))


@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: AnalysisResult, ctx: WorkflowContext[PlanResult]
) -> None:
    plan = mock_plan_experiment()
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
    patch_result = mock_propose_patch(msg.experiment_plan, inp.worktree_path, inp.manifest)

    adapter = CLIProcessAdapter()
    errors = validate_candidate(
        inp.worktree_path, inp.manifest, inp.policy, adapter, inp.baseline_ref
    )

    if errors:
        await ctx.send_message(
            PatchOutput(
                validation_failure=[e.message for e in errors],
                input=inp,
            )
        )
        return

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
        hypothesis="Mock hypothesis",
        change_description=msg.patch_result.change_description,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        metrics_before=inp.baseline_eval.aggregate_metrics,
        metrics_after=eval_result.aggregate_metrics,
    )

    mem_update = mock_summarize_experiment(record)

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
