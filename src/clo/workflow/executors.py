"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  failure_analyst -> experiment_planner -> patch_proposer -> evaluator -> memory_summarizer

The first three executors create real LLM agents with per-iteration skills (ADR-0003, ADR-0004).
Tests mock at the LLM boundary by patching clo.llm.get_openai_client.
"""

from __future__ import annotations

from importlib.resources import files
from typing import TYPE_CHECKING, cast

from agent_framework import WorkflowContext, executor

if TYPE_CHECKING:
    from agent_framework import Skill

from clo.adapters.base import AgentRole, PlatformAdapter, RunContext
from clo.agents.context import CompositeContextProvider, IterationContextProvider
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
from clo.models.evaluation import ExecutionConfig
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
    RouterOutput,
    RunOutput,
    get_iteration_context,
    store_iteration_context,
)

_PROMPTS = files("clo.prompts")
_FAILURE_ANALYST_USER_TMPL = _PROMPTS.joinpath("failure_analyst_user.md").read_text()
_EXPERIMENT_PLANNER_USER_TMPL = _PROMPTS.joinpath("experiment_planner_user.md").read_text()
_PATCH_PROPOSER_USER_TMPL = _PROMPTS.joinpath("patch_proposer_user.md").read_text()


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


def _format_eval_details(details: dict[str, object] | None) -> str:
    if not details:
        return ""

    parts: list[str] = []

    per_field = details.get("per_field")
    if isinstance(per_field, list) and per_field:
        lines = ["Evaluation detail — per-field breakdown:"]
        for entry in per_field:
            if isinstance(entry, dict):
                f = entry.get("field", "?")
                p = entry.get("precision", 0)
                r = entry.get("recall", 0)
                f1 = entry.get("f1", 0)
                lines.append(f"  {f}: precision={p:.3f} recall={r:.3f} f1={f1:.3f}")
        parts.append("\n".join(lines))

    per_case = details.get("per_case")
    if isinstance(per_case, list) and per_case:
        lines = ["Evaluation detail — per-case breakdown:"]
        for entry in per_case:
            if isinstance(entry, dict):
                cid = entry.get("case_id", "?")
                metrics = entry.get("metrics", {})
                errors = entry.get("errors", [])
                line = f"  {cid}: {metrics}"
                if errors:
                    line += f" errors={errors}"
                lines.append(line)
        parts.append("\n".join(lines))

    return "\n\n".join(parts)


def _build_failure_analyst_prompt(iteration_ctx: IterationContext) -> str:
    best = (
        f"Current best metrics: {iteration_ctx.best_metrics}" if iteration_ctx.best_metrics else ""
    )

    if iteration_ctx.history:
        last = iteration_ctx.history[-1]
        history = (
            f"Last experiment ({last.experiment_id}): "
            f"outcome={last.outcome}, "
            f"{last.primary_metric}: {last.primary_before} -> {last.primary_after}"
            f"\nHypothesis: {last.hypothesis}"
            f"\nChange: {last.change_description}"
        )
    else:
        history = "This is the first experiment — no prior results to analyze."

    detail_breakdown = _format_eval_details(iteration_ctx.baseline_eval.details)

    return _FAILURE_ANALYST_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
            "best_metrics_section": best,
            "history_section": history,
            "detail_breakdown_section": detail_breakdown,
        }
    )


def _build_experiment_planner_prompt(
    analysis: FailureAnalysis, iteration_ctx: IterationContext
) -> str:
    surface_desc = ", ".join(f"{e.id} ({e.kind}: {e.path})" for e in iteration_ctx.manifest.surface)
    best = (
        f"Current best metrics: {iteration_ctx.best_metrics}" if iteration_ctx.best_metrics else ""
    )

    return _EXPERIMENT_PLANNER_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "surface_desc": surface_desc,
            "root_causes": analysis.root_causes,
            "failure_modes": analysis.failure_modes,
            "metric_analysis": analysis.metric_analysis,
            "recommendations": analysis.recommendations,
            "best_metrics_section": best,
        }
    )


def _build_patch_proposer_prompt(plan: ExperimentPlan) -> str:
    return _PATCH_PROPOSER_USER_TMPL.format_map(
        {
            "hypothesis": plan.hypothesis,
            "target_surfaces": plan.target_surfaces,
            "change_strategy": plan.change_strategy,
            "expected_impact": plan.expected_impact,
        }
    )


@executor(id="failure_analyst")
async def failure_analyst_executor(
    msg: IterationInput, ctx: WorkflowContext[AnalysisResult]
) -> None:
    iteration_ctx = store_iteration_context(ctx, msg)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    dynamic_prompt = _build_failure_analyst_prompt(iteration_ctx)
    agent = create_failure_analyst_agent(
        deployment,
        skills,
        context_providers=[IterationContextProvider(dynamic_prompt)],
    )

    response = await agent.run(
        "Analyze the current state.", options={"response_format": FailureAnalysis}
    )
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
    dynamic_prompt = _build_experiment_planner_prompt(msg.failure_analysis, iteration_ctx)
    agent = create_experiment_planner_agent(
        deployment,
        skills,
        context_providers=[IterationContextProvider(dynamic_prompt)],
    )

    response = await agent.run(
        "Propose the next experiment.", options={"response_format": ExperimentPlan}
    )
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
    dynamic_prompt = _build_patch_proposer_prompt(plan)
    iteration_provider = IterationContextProvider(dynamic_prompt)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
    )
    role: AgentRole = "patch_proposer"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider(role, msg, run_ctx)

    from agent_framework import ContextProvider as _ContextProvider

    providers: list[_ContextProvider] = [iteration_provider]
    if adapter_provider is not None:
        providers.append(adapter_provider)
    composite = CompositeContextProvider(providers)

    agent = create_patch_proposer_agent(
        deployment,
        skills,
        context_providers=[composite],
        addendum=addendum,
    )

    response = await agent.run(
        "Implement the experiment plan.", options={"response_format": PatchResult}
    )
    patch_result = response.value
    if patch_result is None:
        await ctx.send_message(PatchOutput(validation_failure=["agent_produced_no_output"]))
        return

    await ctx.send_message(PatchOutput(patch_result=patch_result))


@executor(id="runner")
async def runner_executor(msg: PatchOutput, ctx: WorkflowContext[RunOutput]) -> None:
    if msg.validation_failure or msg.patch_result is None:
        await ctx.send_message(
            RunOutput(
                validation_failure=msg.validation_failure or ["no_patch"],
                patch_result=msg.patch_result,
            )
        )
        return

    iteration_ctx = get_iteration_context(ctx)
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    exec_config = ExecutionConfig(
        policy_path=iteration_ctx.worktree_path / "clo" / "policy.yaml",
        trace_dir=iteration_ctx.worktree_path / "clo" / "traces",
        output_dir=iteration_ctx.output_dir,
        env={},
    )
    runner_output = adapter.run(iteration_ctx.worktree_path, iteration_ctx.manifest, exec_config)
    await ctx.send_message(RunOutput(runner_output=runner_output, patch_result=msg.patch_result))


@executor(id="result_router")
async def result_router_executor(msg: RunOutput, ctx: WorkflowContext[RouterOutput]) -> None:
    if msg.validation_failure:
        await ctx.send_message(
            RouterOutput(
                runner_output=msg.runner_output,
                patch_result=msg.patch_result,
                comparable=False,
            )
        )
        return

    iteration_ctx = get_iteration_context(ctx)
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    comparable = adapter.has_comparable_output(msg.runner_output)
    await ctx.send_message(
        RouterOutput(
            runner_output=msg.runner_output,
            patch_result=msg.patch_result,
            comparable=comparable,
        )
    )


@executor(id="evaluation")
async def evaluation_executor(msg: RouterOutput, ctx: WorkflowContext[EvalOutput]) -> None:
    if not msg.comparable:
        # Failure path placeholder — replaced in #6 with interpretive failure routing.
        raise NotImplementedError(
            "Failure path: runner produced no comparable output. "
            "Interpretive failure routing lands in issue #6."
        )

    iteration_ctx = get_iteration_context(ctx)
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    eval_result = adapter.evaluate(
        msg.runner_output, iteration_ctx.worktree_path, iteration_ctx.manifest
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
    is_improvement = _is_improvement(primary_before, primary_after, direction)
    outcome = "success" if is_improvement else "revise"

    record = ExperimentRecord(
        run_id=iteration_ctx.run_id,
        experiment_id=iteration_ctx.experiment_id,
        outcome=outcome,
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

    if outcome == "success":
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
                reason="No improvement",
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
