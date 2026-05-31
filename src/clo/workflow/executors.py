"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  experiment_planner -> patch_proposer -> runner -> result_router
    -> (success) evaluation -> success_evaluator -> memory_summarizer
    -> (failure) failure_evaluator -> patch_proposer (repair, up to cap) or memory_summarizer (revise)

The planner runs at iteration start; success_evaluator and failure_evaluator produce the
commit envelope directly. Tests mock at the LLM boundary (ADR-0003, ADR-0004).
"""

from __future__ import annotations

from importlib.resources import files
from typing import TYPE_CHECKING, cast

from agent_framework import WorkflowContext, executor

if TYPE_CHECKING:
    from agent_framework import Skill

from clo.adapters.base import AgentRole, PlatformAdapter, ProposerCheckObjection, RunContext
from clo.agents.context import (
    CompositeContextProvider,
    IterationContextProvider,
    RepairContextProvider,
)
from clo.agents.experiment_planner import create_experiment_planner_agent
from clo.agents.failure_evaluator import create_failure_evaluator_agent
from clo.agents.memory_summarizer import create_memory_summarizer_agent
from clo.agents.patch_proposer import create_patch_proposer_agent
from clo.agents.proposer_critic import create_proposer_critic
from clo.agents.success_evaluator import create_success_evaluator_agent
from clo.core.git_ops import experiment_branch_name, get_diff_stat, get_diff_text
from clo.core.proposer_precheck import check_surface_compliance, check_syntax
from clo.llm import CostTracker
from clo.models.agents import (
    ExperimentPlan,
    FailedDirection,
    FailureAnalysis,
    Lesson,
    MemoryUpdate,
    ProposerResult,
    SuccessAnalysis,
)
from clo.models.evaluation import ExecutionConfig
from clo.models.experiment import ExperimentRecord
from clo.skills.diff_reader import build_diff_reader
from clo.skills.history_explorer import build_history_explorer
from clo.skills.memory_reader import build_memory_reader
from clo.skills.patch_validator import build_patch_validator
from clo.skills.patch_writer import build_patch_writer
from clo.skills.surface_reader import build_surface_reader

from .messages import (
    AbandonSignal,
    EvalOutput,
    FailureEvalOutput,
    IterationContext,
    IterationInput,
    IterationOutput,
    PatchOutput,
    PlanResult,
    RouterOutput,
    RunOutput,
    SuccessEvalOutput,
    ValidatorOutput,
    ValidatorReport,
    get_iteration_context,
    store_iteration_context,
)

_PROMPTS = files("clo.prompts")
_EXPERIMENT_PLANNER_USER_TMPL = _PROMPTS.joinpath("experiment_planner_user.md").read_text()
_PATCH_PROPOSER_USER_TMPL = _PROMPTS.joinpath("patch_proposer_user.md").read_text()
_SUCCESS_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("success_evaluator_user.md").read_text()
_FAILURE_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("failure_evaluator_user.md").read_text()
_MEMORY_SUCCESS_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_success_user.md").read_text()
_MEMORY_REVISE_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_revise_user.md").read_text()
_MEMORY_ABANDONED_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_abandoned_user.md").read_text()

_PLAN_STATE_KEY = "experiment_plan"
_REPAIR_ATTEMPTS_KEY = "repair_attempts"
_REPAIR_HISTORY_KEY = "repair_history"
_PROPOSER_CHECK_ATTEMPTS_KEY = "proposer_check_attempts"
_NONBLOCKING_OBJECTIONS_KEY = "nonblocking_objections"
_PROPOSER_CRITIC_USER_TMPL = _PROMPTS.joinpath("proposer_critic_user.md").read_text()


def _record_usage(iteration_ctx: IterationContext, response: object) -> None:
    """Attribute token usage from an ``agent.run`` response to the iteration's tracker.

    Centralizing the read keeps every executor's emit point uniform — a new
    role can't forget to attribute its cost. Silently no-ops when no tracker
    is threaded (older callers, unit tests that don't supply one) or when
    the response carries no ``usage_details`` (some providers / mocked
    responses). Issue #15.
    """
    tracker: CostTracker | None = iteration_ctx.cost_tracker
    if tracker is None:
        return
    deployment = iteration_ctx.policy.optimizer.deployment
    tracker.record_agent_response(deployment=deployment, response=response)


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


def _format_trace(stream: str | None, *, limit: int = 500) -> str:
    """Render a runner stream for the failure-evaluator prompt.

    Distinguishes uncaptured (``None`` → ``(not captured)``) from
    captured-empty (``""`` → ``(empty)``) so the agent can tell silence
    from missing evidence — see ``RunnerOutput`` docstring.
    """
    if stream is None:
        return "(not captured)"
    if stream == "":
        return "(empty)"
    return stream[:limit]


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


def _build_experiment_planner_prompt(iteration_ctx: IterationContext) -> str:
    surface_desc = ", ".join(f"{e.id} ({e.kind}: {e.path})" for e in iteration_ctx.manifest.surface)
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

    return _EXPERIMENT_PLANNER_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "surface_desc": surface_desc,
            "history_section": history,
            "best_metrics_section": best,
            "detail_breakdown_section": detail_breakdown,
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


def _build_success_evaluator_prompt(
    eval_output: EvalOutput, iteration_ctx: IterationContext, plan: ExperimentPlan
) -> str:
    best = (
        f"Current best metrics: {iteration_ctx.best_metrics}" if iteration_ctx.best_metrics else ""
    )
    detail_breakdown = _format_eval_details(eval_output.evaluation_result.details)
    proposer = eval_output.proposer_result
    rationale = proposer.rationale if proposer else "unknown"

    return _SUCCESS_EVALUATOR_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
            "best_metrics_section": best,
            "current_metrics": eval_output.evaluation_result.aggregate_metrics,
            "hypothesis": plan.hypothesis,
            "rationale": rationale,
            "detail_breakdown_section": detail_breakdown,
        }
    )


def _build_failure_evaluator_prompt(
    router_output: RouterOutput,
    iteration_ctx: IterationContext,
    repair_history: list[str],
    plan: ExperimentPlan,
) -> str:
    proposer = router_output.proposer_result
    rationale = proposer.rationale if proposer else "unknown"
    runner = router_output.runner_output

    repair_history_section = ""
    if repair_history:
        attempts = "\n".join(f"  Attempt {i + 1}: {a}" for i, a in enumerate(repair_history))
        repair_history_section = f"\nPrior repair attempts:\n{attempts}"

    return _FAILURE_EVALUATOR_USER_TMPL.format_map(
        {
            "primary_metric": iteration_ctx.policy.objective.primary_metric,
            "direction": iteration_ctx.policy.objective.direction.value,
            "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
            "hypothesis": plan.hypothesis,
            "rationale": rationale,
            "exit_code": runner.exit_code if runner else "N/A",
            "stdout": _format_trace(runner.stdout) if runner else "(no runner output)",
            "stderr": _format_trace(runner.stderr) if runner else "(no runner output)",
            "repair_history_section": repair_history_section,
        }
    )


@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: IterationInput, ctx: WorkflowContext[PlanResult]
) -> None:
    iteration_ctx = store_iteration_context(ctx, msg)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    dynamic_prompt = _build_experiment_planner_prompt(iteration_ctx)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
        repair_attempts=iteration_ctx.repair_attempts,
    )
    role: AgentRole = "experiment_planner"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider(role, msg, run_ctx)

    from agent_framework import ContextProvider as _ContextProvider

    providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        providers.append(adapter_provider)
    composite = CompositeContextProvider(providers)

    agent = create_experiment_planner_agent(
        deployment,
        skills,
        context_providers=[composite],
        addendum=addendum,
    )

    response = await agent.run(
        "Propose the next experiment.", options={"response_format": ExperimentPlan}
    )
    _record_usage(iteration_ctx, response)
    plan = response.value
    if plan is None:
        plan = ExperimentPlan(
            hypothesis="Unable to produce experiment plan",
            stop_recommendation=True,
            stop_reason="Planner could not generate a plan",
        )

    raw_plan_result = PlanResult(
        experiment_plan=plan,
        stop_recommendation=plan.stop_recommendation,
        stop_reason=plan.stop_reason or "",
    )
    processed = adapter.post_process(role, raw_plan_result)  # type: ignore[arg-type]
    plan_result = cast(PlanResult, processed)

    ctx.set_state(_PLAN_STATE_KEY, plan_result.experiment_plan)
    ctx.set_state(_REPAIR_ATTEMPTS_KEY, 0)
    ctx.set_state(_REPAIR_HISTORY_KEY, [])

    await ctx.send_message(plan_result)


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
    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
        repair_attempts=repair_attempts,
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
        "Implement the experiment plan.", options={"response_format": ProposerResult}
    )
    _record_usage(iteration_ctx, response)
    proposer_result = response.value
    if proposer_result is None:
        await ctx.send_message(PatchOutput(validation_failure=["agent_produced_no_output"]))
        return

    raw_patch_output = PatchOutput(proposer_result=proposer_result)
    processed = adapter.post_process(role, raw_patch_output)  # type: ignore[arg-type]
    await ctx.send_message(cast(PatchOutput, processed))


def _mechanical_precheck(iteration_ctx: IterationContext) -> list[str]:
    """Run the mechanical pre-check: surface compliance + syntax + adapter diff hook.

    Returns a list of error messages; empty list means the pre-check passed.
    The pre-check has no LLM dependency and fails in milliseconds.

    Order matches the cost gradient — cheapest first:
      1. surface-path compliance (optimus-owned)
      2. file syntax (optimus-owned)
      3. ``adapter.proposer_precheck`` (adapter-owned, e.g. freeze-list rules)
    """
    errors: list[str] = []
    worktree = iteration_ctx.worktree_path

    try:
        changed_files = get_diff_stat(cwd=worktree, baseline=iteration_ctx.baseline_ref)
    except Exception as e:
        return [f"diff failed: {e}"]

    surface_errs = check_surface_compliance(changed_files, iteration_ctx.manifest.surface)
    errors.extend(f"{e.path}: {e.message}" for e in surface_errs)

    for rel in changed_files:
        target = worktree / rel
        for syn_err in check_syntax(target):
            errors.append(f"{rel}: {syn_err.message}")

    if errors:
        return errors

    if not changed_files:
        # Nothing changed — adapter hook has no diff to police.
        return errors

    # Adapter-owned diff pre-check — only invoked when surface + syntax pass,
    # so the diff text we hand it is structurally well-formed.
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    try:
        diff_text = get_diff_text(cwd=worktree, baseline=iteration_ctx.baseline_ref)
    except Exception as e:
        return [f"diff read failed: {e}"]

    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
    )
    adapter_objections = adapter.proposer_precheck(diff_text, run_ctx)
    errors.extend(f"adapter.proposer_precheck: {o.message}" for o in adapter_objections)

    return errors


def _build_proposer_critic_prompt(proposer: ProposerResult, plan: ExperimentPlan) -> str:
    return _PROPOSER_CRITIC_USER_TMPL.format_map(
        {
            "hypothesis": plan.hypothesis,
            "change_strategy": plan.change_strategy,
            "rationale": proposer.rationale or "(no rationale)",
        }
    )


@executor(id="validator")
async def validator_executor(
    msg: PatchOutput, ctx: WorkflowContext[ValidatorOutput | PlanResult | AbandonSignal]
) -> None:
    """Mechanical pre-check + adversarial LLM validator with bounded retry.

    Order:
      1. Mechanical pre-check (cheap, deterministic). On fail → return to proposer.
      2. Adversarial LLM agent. `high` objections → return to proposer; medium/low recorded.

    Mechanical-fail and adversarial-`high`-block share `proposer_check_retry_cap`.
    On burnout the executor emits a `ValidatorOutput(burnout=True)` so the iteration
    can halt cleanly.
    """
    if msg.validation_failure or msg.proposer_result is None:
        # No patch produced — skip validation, hand control downstream.
        await ctx.send_message(
            ValidatorOutput(
                proposer_result=msg.proposer_result,
                blocked=False,
            )
        )
        return

    iteration_ctx = get_iteration_context(ctx)
    proposer = msg.proposer_result
    cap: int = iteration_ctx.policy.stop_conditions.proposer_check_retry_cap
    attempts: int = ctx.get_state(_PROPOSER_CHECK_ATTEMPTS_KEY) or 0

    def _block_and_retry(reason: str) -> ValidatorOutput | None:
        nonlocal attempts
        attempts += 1
        ctx.set_state(_PROPOSER_CHECK_ATTEMPTS_KEY, attempts)
        if attempts > cap:
            return ValidatorOutput(
                proposer_result=proposer,
                blocked=True,
                block_reason=reason,
                burnout=True,
            )
        return None

    # 1. Mechanical pre-check — fail fast, no LLM.
    mech_errors = _mechanical_precheck(iteration_ctx)
    if mech_errors:
        reason = "Mechanical validation failed:\n" + "\n".join(f"- {e}" for e in mech_errors)
        burnout_out = _block_and_retry(reason)
        if burnout_out is not None:
            await ctx.send_message(burnout_out)
            return
        # Loop back to proposer with the parser error as a directive.
        plan: ExperimentPlan | None = ctx.get_state(_PLAN_STATE_KEY)
        if plan is None:
            plan = ExperimentPlan(hypothesis="Unknown — plan state lost")
        ctx.set_state("_validator_directive", reason)
        await ctx.send_message(PlanResult(experiment_plan=plan, stop_recommendation=False))
        return

    # 2. Adversarial LLM agent.
    deployment = iteration_ctx.policy.optimizer.deployment
    skills = [
        build_patch_validator(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
            baseline_ref=iteration_ctx.baseline_ref,
        ),
        build_diff_reader(
            worktree_path=iteration_ctx.worktree_path,
            baseline_ref=iteration_ctx.baseline_ref,
        ),
    ]
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = _build_proposer_critic_prompt(
        proposer or ProposerResult(rationale="(no rationale)"), plan
    )

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
        repair_attempts=ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0,
    )
    role: AgentRole = "validator"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider(role, msg, run_ctx)

    from agent_framework import ContextProvider as _ContextProvider

    providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        providers.append(adapter_provider)
    composite = CompositeContextProvider(providers)

    agent = create_proposer_critic(
        deployment,
        skills,
        context_providers=[composite],
        addendum=addendum,
    )

    response = await agent.run(
        "Review the proposed patch.", options={"response_format": ValidatorReport}
    )
    _record_usage(iteration_ctx, response)
    report = response.value or ValidatorReport()

    high_objections = [o for o in report.objections if o.severity == "high"]
    other_objections = [o for o in report.objections if o.severity != "high"]

    # Record medium/low on iteration state for downstream visibility.
    recorded: list[ProposerCheckObjection] = ctx.get_state(_NONBLOCKING_OBJECTIONS_KEY) or []
    recorded = [*recorded, *other_objections]
    ctx.set_state(_NONBLOCKING_OBJECTIONS_KEY, recorded)

    raw_output = ValidatorOutput(
        proposer_result=proposer,
        blocked=bool(high_objections),
        block_reason="\n".join(o.message for o in high_objections),
        nonblocking_objections=other_objections,
    )
    processed = adapter.post_process(role, raw_output)  # type: ignore[arg-type]
    validator_out = cast(ValidatorOutput, processed)

    if validator_out.blocked:
        burnout_out = _block_and_retry(validator_out.block_reason)
        if burnout_out is not None:
            await ctx.send_message(burnout_out)
            return
        # Loop back to proposer with the high-severity objection as a directive.
        plan_state: ExperimentPlan | None = ctx.get_state(_PLAN_STATE_KEY)
        if plan_state is None:
            plan_state = ExperimentPlan(hypothesis="Unknown — plan state lost")
        ctx.set_state("_validator_directive", validator_out.block_reason)
        await ctx.send_message(PlanResult(experiment_plan=plan_state, stop_recommendation=False))
        return

    await ctx.send_message(validator_out)


@executor(id="runner")
async def runner_executor(
    msg: ValidatorOutput, ctx: WorkflowContext[RunOutput | AbandonSignal]
) -> None:
    if msg.burnout:
        await ctx.send_message(
            AbandonSignal(
                reason="proposer_check_burnout",
                diagnosis=msg.block_reason,
                proposer_result=msg.proposer_result,
            )
        )
        return
    if msg.proposer_result is None:
        await ctx.send_message(
            RunOutput(
                validation_failure=["no_patch"],
                proposer_result=msg.proposer_result,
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
    await ctx.send_message(
        RunOutput(runner_output=runner_output, proposer_result=msg.proposer_result)
    )


@executor(id="result_router")
async def result_router_executor(msg: RunOutput, ctx: WorkflowContext[RouterOutput]) -> None:
    if msg.validation_failure:
        await ctx.send_message(
            RouterOutput(
                runner_output=msg.runner_output,
                proposer_result=msg.proposer_result,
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
            proposer_result=msg.proposer_result,
            comparable=comparable,
        )
    )


@executor(id="evaluation")
async def evaluation_executor(msg: RouterOutput, ctx: WorkflowContext[EvalOutput]) -> None:
    iteration_ctx = get_iteration_context(ctx)
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    eval_result = adapter.evaluate(
        msg.runner_output, iteration_ctx.worktree_path, iteration_ctx.manifest
    )
    await ctx.send_message(
        EvalOutput(
            evaluation_result=eval_result,
            proposer_result=msg.proposer_result,
        )
    )


@executor(id="success_evaluator")
async def success_evaluator_executor(
    msg: EvalOutput, ctx: WorkflowContext[SuccessEvalOutput]
) -> None:
    iteration_ctx = get_iteration_context(ctx)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = _build_success_evaluator_prompt(msg, iteration_ctx, plan)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
        repair_attempts=repair_attempts,
    )
    role: AgentRole = "success_evaluator"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider(role, msg, run_ctx)

    from agent_framework import ContextProvider as _ContextProvider

    providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        providers.append(adapter_provider)
    composite = CompositeContextProvider(providers)

    agent = create_success_evaluator_agent(
        deployment,
        skills,
        context_providers=[composite],
        addendum=addendum,
    )

    response = await agent.run(
        "Evaluate this successful run.", options={"response_format": SuccessAnalysis}
    )
    _record_usage(iteration_ctx, response)
    analysis = response.value
    if analysis is None:
        analysis = SuccessAnalysis(
            lesson="Approach worked.",
            success_summary="Successful experiment.",
        )

    raw_output = SuccessEvalOutput(
        success_analysis=analysis,
        proposer_result=msg.proposer_result,
        evaluation_result=msg.evaluation_result,
    )
    processed = adapter.post_process(role, raw_output)  # type: ignore[arg-type]
    await ctx.send_message(processed)  # type: ignore[arg-type]


@executor(id="failure_evaluator")
async def failure_evaluator_executor(
    msg: RouterOutput,
    ctx: WorkflowContext[FailureEvalOutput | PlanResult | AbandonSignal],
) -> None:
    iteration_ctx = get_iteration_context(ctx)

    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    repair_history: list[str] = ctx.get_state(_REPAIR_HISTORY_KEY) or []
    repair_cap: int = iteration_ctx.policy.stop_conditions.repair_attempts_cap

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = _build_failure_evaluator_prompt(msg, iteration_ctx, repair_history, plan)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
        repair_attempts=repair_attempts,
    )
    role: AgentRole = "failure_evaluator"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider(role, msg, run_ctx)

    from agent_framework import ContextProvider as _ContextProvider

    providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        providers.append(adapter_provider)
    composite = CompositeContextProvider(providers)

    agent = create_failure_evaluator_agent(
        deployment,
        skills,
        context_providers=[composite],
        addendum=addendum,
    )

    response = await agent.run(
        "Diagnose this failure.", options={"response_format": FailureAnalysis}
    )
    _record_usage(iteration_ctx, response)
    analysis = response.value

    if analysis is None:
        # Malformed output — abandon iteration with marker reason.
        await ctx.send_message(
            AbandonSignal(
                reason="analyst-malformed",
                diagnosis="Failure evaluator produced no parseable output.",
                proposer_result=msg.proposer_result,
            )
        )
        return

    raw_output = FailureEvalOutput(
        failure_analysis=analysis,
        proposer_result=msg.proposer_result,
        runner_output=msg.runner_output,
    )
    processed = adapter.post_process(role, raw_output)  # type: ignore[arg-type]
    failure_eval = cast(FailureEvalOutput, processed)

    if failure_eval.failure_analysis.repair_target == "repair" and repair_attempts >= repair_cap:
        # Repair-burnout: abandon iteration rather than commit a forced revise.
        await ctx.send_message(
            AbandonSignal(
                reason="repair-burnout",
                diagnosis=failure_eval.failure_analysis.diagnosis,
                proposer_result=msg.proposer_result,
            )
        )
        return

    if failure_eval.failure_analysis.repair_target == "repair" and repair_attempts < repair_cap:
        # Repair path: loop back to patch_proposer with RepairContextProvider
        repair_direction = (
            failure_eval.failure_analysis.repair_direction
            or failure_eval.failure_analysis.diagnosis
        )
        repair_history = [*list(repair_history), repair_direction]
        repair_attempts += 1
        ctx.set_state(_REPAIR_ATTEMPTS_KEY, repair_attempts)
        ctx.set_state(_REPAIR_HISTORY_KEY, repair_history)

        stored_plan: ExperimentPlan | None = ctx.get_state(_PLAN_STATE_KEY)
        if stored_plan is None:
            stored_plan = ExperimentPlan(hypothesis="Unknown — plan state lost")

        repair_provider = RepairContextProvider(
            original_plan=f"Hypothesis: {stored_plan.hypothesis}\nStrategy: {stored_plan.change_strategy}",
            repair_direction=repair_direction,
            prior_repair_attempts=repair_history[:-1],
        )

        # Attach repair provider to context so patch_proposer picks it up
        ctx.set_state("_repair_provider", repair_provider)

        await ctx.send_message(
            PlanResult(
                experiment_plan=stored_plan,
                stop_recommendation=False,
            )
        )
        return

    # Revise path or burnout: send FailureEvalOutput to memory_summarizer
    await ctx.send_message(failure_eval)


class _SuccessMemoryContextProvider(IterationContextProvider):
    """Outcome-specific context provider for successful iterations."""


class _ReviseMemoryContextProvider(IterationContextProvider):
    """Outcome-specific context provider for revise (committed-failure) iterations."""


class _AbandonedMemoryContextProvider(IterationContextProvider):
    """Outcome-specific context provider for abandoned iterations."""


def _build_memory_summarizer_prompt(
    msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
    iteration_ctx: IterationContext,
    plan: ExperimentPlan,
) -> tuple[str, IterationContextProvider]:
    """Render the per-outcome user-prompt + return the role-specific context provider.

    Three outcome-specific `ContextProvider`s are wired here; the provider class
    encodes which outcome the prompt was built for (a per-issue-#9 requirement
    that the provider, not just the prompt, is outcome-specific).
    """
    direction = iteration_ctx.policy.objective.direction.value
    primary_metric = iteration_ctx.policy.objective.primary_metric

    if isinstance(msg, SuccessEvalOutput):
        proposer = msg.proposer_result
        prompt = _MEMORY_SUCCESS_USER_TMPL.format_map(
            {
                "primary_metric": primary_metric,
                "direction": direction,
                "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
                "result_metrics": msg.evaluation_result.aggregate_metrics,
                "hypothesis": plan.hypothesis,
                "rationale": proposer.rationale if proposer else "",
                "lesson": msg.success_analysis.lesson,
                "success_summary": msg.success_analysis.success_summary,
            }
        )
        return prompt, _SuccessMemoryContextProvider(prompt)

    if isinstance(msg, FailureEvalOutput):
        proposer = msg.proposer_result
        analysis = msg.failure_analysis
        prompt = _MEMORY_REVISE_USER_TMPL.format_map(
            {
                "primary_metric": primary_metric,
                "direction": direction,
                "baseline_metrics": iteration_ctx.baseline_eval.aggregate_metrics,
                "hypothesis": plan.hypothesis,
                "rationale": proposer.rationale if proposer else "",
                "diagnosis": analysis.diagnosis,
                "revise_direction": analysis.revise_direction or analysis.diagnosis,
            }
        )
        return prompt, _ReviseMemoryContextProvider(prompt)

    # AbandonSignal
    prompt = _MEMORY_ABANDONED_USER_TMPL.format_map(
        {
            "reason": msg.reason,
            "diagnosis": msg.diagnosis or "(no diagnosis)",
        }
    )
    return prompt, _AbandonedMemoryContextProvider(prompt)


def _fallback_memory_update(
    msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
    record_hypothesis: str,
) -> MemoryUpdate:
    """Deterministic fallback when the summarizer LLM returns no parseable output."""
    if isinstance(msg, SuccessEvalOutput):
        return MemoryUpdate(
            lessons=[
                Lesson(
                    title=f"Successful: {record_hypothesis[:50]}",
                    body=msg.success_analysis.lesson,
                )
            ]
        )
    if isinstance(msg, FailureEvalOutput):
        analysis = msg.failure_analysis
        revise_dir = analysis.revise_direction or analysis.diagnosis
        return MemoryUpdate(
            failed_directions=[
                FailedDirection(
                    title=f"Failed: {record_hypothesis[:50]}",
                    body=analysis.diagnosis,
                    reason=revise_dir,
                )
            ]
        )
    # AbandonSignal: marker line per PRD §"Workflow control flow".
    return MemoryUpdate(
        failed_directions=[
            FailedDirection(
                title=f"[abandoned: {msg.reason}]",
                body=msg.diagnosis or "(no diagnosis)",
                reason=msg.reason,
            )
        ]
    )


def _ensure_abandoned_marker(update: MemoryUpdate, reason: str, diagnosis: str) -> MemoryUpdate:
    """Guarantee abandoned summaries carry a `[abandoned: <reason>]` titled entry."""
    marker = f"[abandoned: {reason}]"
    if any(d.title.startswith(marker) for d in update.failed_directions):
        return update
    update.failed_directions.append(
        FailedDirection(
            title=marker,
            body=diagnosis or "(no diagnosis)",
            reason=reason,
        )
    )
    return update


async def _run_memory_summarizer_agent(
    msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
    iteration_ctx: IterationContext,
    ctx: WorkflowContext[None, IterationOutput],
) -> MemoryUpdate | None:
    """Invoke the LLM memory_summarizer agent and return its `MemoryUpdate` (or None)."""
    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    _, outcome_provider = _build_memory_summarizer_prompt(msg, iteration_ctx, plan)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    run_ctx = RunContext(
        manifest=iteration_ctx.manifest,
        policy=iteration_ctx.policy,
        history=list(iteration_ctx.history),
        iteration_index=len(iteration_ctx.history),
        repair_attempts=repair_attempts,
    )
    role: AgentRole = "memory_summarizer"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider(role, msg, run_ctx)

    from agent_framework import ContextProvider as _ContextProvider

    providers: list[_ContextProvider] = [outcome_provider]
    if adapter_provider is not None:
        providers.append(adapter_provider)
    composite = CompositeContextProvider(providers)

    agent = create_memory_summarizer_agent(
        deployment,
        skills,
        context_providers=[composite],
        addendum=addendum,
    )

    response = await agent.run(
        "Summarize this iteration into a memory update.",
        options={"response_format": MemoryUpdate},
    )
    _record_usage(iteration_ctx, response)
    update = response.value
    if update is None:
        return None
    processed = adapter.post_process(role, update)
    return cast(MemoryUpdate, processed)


@executor(id="memory_summarizer")
async def memory_summarizer_executor(
    msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
    ctx: WorkflowContext[None, IterationOutput],
) -> None:
    iteration_ctx = get_iteration_context(ctx)

    if not isinstance(msg, (SuccessEvalOutput, FailureEvalOutput, AbandonSignal)):
        await ctx.yield_output(IterationOutput(stop_recommendation=True, stop_reason="No output"))
        return

    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    primary_metric = iteration_ctx.policy.objective.primary_metric
    plan: ExperimentPlan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")

    # Build the experiment record (success/revise) — abandoned has none.
    # Hypothesis comes from the planner; change_description from the proposer's rationale.
    record: ExperimentRecord | None = None
    record_hypothesis = ""

    if isinstance(msg, SuccessEvalOutput):
        proposer = msg.proposer_result
        if not proposer:
            await ctx.yield_output(
                IterationOutput(stop_recommendation=True, stop_reason="No patch")
            )
            return
        primary_before = iteration_ctx.best_metrics.get(
            primary_metric
        ) or iteration_ctx.baseline_eval.aggregate_metrics.get(primary_metric)
        primary_after = msg.evaluation_result.aggregate_metrics.get(primary_metric)
        record_hypothesis = plan.hypothesis
        record = ExperimentRecord(
            run_id=iteration_ctx.run_id,
            experiment_id=iteration_ctx.experiment_id,
            outcome="success",
            hypothesis=plan.hypothesis,
            change_description=proposer.rationale,
            lesson=msg.success_analysis.lesson,
            primary_metric=primary_metric,
            primary_before=primary_before,
            primary_after=primary_after,
            metrics_before=iteration_ctx.baseline_eval.aggregate_metrics,
            metrics_after=msg.evaluation_result.aggregate_metrics,
            repair_attempts=repair_attempts,
        )
    elif isinstance(msg, FailureEvalOutput):
        proposer = msg.proposer_result
        if not proposer:
            await ctx.yield_output(
                IterationOutput(stop_recommendation=True, stop_reason="No patch")
            )
            return
        primary_before = iteration_ctx.best_metrics.get(
            primary_metric
        ) or iteration_ctx.baseline_eval.aggregate_metrics.get(primary_metric)
        record_hypothesis = plan.hypothesis
        record = ExperimentRecord(
            run_id=iteration_ctx.run_id,
            experiment_id=iteration_ctx.experiment_id,
            outcome="revise",
            hypothesis=plan.hypothesis,
            change_description=proposer.rationale,
            lesson="",
            primary_metric=primary_metric,
            primary_before=primary_before,
            primary_after=None,
            metrics_before=iteration_ctx.baseline_eval.aggregate_metrics,
            metrics_after={},
            repair_attempts=repair_attempts,
        )

    # Run the LLM summarizer; fall back to a deterministic update if it fails.
    try:
        mem_update = await _run_memory_summarizer_agent(msg, iteration_ctx, ctx)
    except Exception:
        mem_update = None
    if mem_update is None:
        mem_update = _fallback_memory_update(msg, record_hypothesis)

    if isinstance(msg, AbandonSignal):
        mem_update = _ensure_abandoned_marker(mem_update, msg.reason, msg.diagnosis)
        await ctx.yield_output(
            IterationOutput(
                kind="abandoned",
                abandon_reason=msg.reason,
                failure_diagnosis=msg.diagnosis,
                memory_update=mem_update,
            )
        )
        return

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
