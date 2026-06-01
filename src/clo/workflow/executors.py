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
from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_framework import Agent, Skill

from clo.adapters.base import AgentRole, PlatformAdapter
from clo.agents.context import (
    CompositeContextProvider,
    IterationContextProvider,
    RepairContextProvider,
)
from clo.agents.experiment_planner import create_experiment_planner_agent
from clo.agents.failure_evaluator import create_failure_evaluator_agent
from clo.agents.memory_summarizer import create_memory_summarizer_agent
from clo.agents.patch_proposer import create_patch_proposer_agent
from clo.agents.success_evaluator import create_success_evaluator_agent
from clo.core.abandon_envelope import (
    AbandonedEnvelope,
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
    RoleMalformedReason,
)
from clo.core.git_ops import experiment_branch_name, get_diff_stat, get_diff_text
from clo.core.proposer_precheck import check_surface_compliance, check_syntax
from clo.core.proposer_role_loop import (
    ProposerCheckBurnout,
    ProposerCheckPassed,
    ProposerLoopInputs,
    run_proposer_role_loop,
)
from clo.core.role_loop import RolePassed, RoleSchemaBurnout, run_role_loop
from clo.llm import CostTracker, TransientCallError, classified_run
from clo.messages import (
    AbandonSignal,
    EvalOutput,
    FailureEvalOutput,
    IterationContext,
    IterationInput,
    IterationOutput,
    PlanResult,
    ProposerOutput,
    RepairRequest,
    RouterOutput,
    RunOutput,
    SuccessEvalOutput,
    get_iteration_context,
    store_iteration_context,
)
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
from clo.skills.history_explorer import build_history_explorer
from clo.skills.memory_reader import build_memory_reader
from clo.skills.patch_validator import build_patch_validator
from clo.skills.patch_writer import build_patch_writer
from clo.skills.surface_reader import build_surface_reader

_PROMPTS = files("clo.prompts")
_EXPERIMENT_PLANNER_USER_TMPL = _PROMPTS.joinpath("experiment_planner_user.md").read_text()
_PATCH_PROPOSER_USER_TMPL = _PROMPTS.joinpath("patch_proposer_user.md").read_text()
_SUCCESS_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("success_evaluator_user.md").read_text()
_FAILURE_EVALUATOR_USER_TMPL = _PROMPTS.joinpath("failure_evaluator_user.md").read_text()
_MEMORY_SUCCESS_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_success_user.md").read_text()
_MEMORY_REVISE_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_revise_user.md").read_text()
_MEMORY_ABANDONED_USER_TMPL = _PROMPTS.joinpath("memory_summarizer_abandoned_user.md").read_text()

_PLAN_STATE_KEY = "experiment_plan"
# Read by ``memory_summarizer`` so ``ExperimentRecord`` carries
# ``repair_attempts``. The actual repair-direction history rides on the
# :class:`RepairRequest` edge — only the failure_evaluator owns the
# accumulator slot below.
_REPAIR_ATTEMPTS_KEY = "repair_attempts"
# Failure-evaluator-private accumulator. Each repair round appends the new
# direction; the slot is never read by another executor — the proposer gets
# its prior-attempts list from ``RepairRequest.prior_repair_attempts`` on
# the message edge instead.
_FAILURE_EVAL_REPAIR_HISTORY_KEY = "failure_evaluator.repair_history"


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


async def _run_role_agent[RoleResponse: BaseModel](
    agent: Agent,
    trigger: str,
    *,
    response_format: type[RoleResponse],
    iteration_ctx: IterationContext,
) -> RoleResponse:
    """Run an LLM role agent and return its parsed structured value.

    Every Role's emit point in this module routes through
    :func:`clo.llm.classified_run` so transient infrastructure failures
    raise :class:`clo.llm.TransientCallError` (run-loop halts the chain,
    PRD #17 Slice 1) and malformed responses (schema mismatch, JSON parse
    failure, empty content) raise :class:`clo.llm.StructuredOutputError`
    (caller's retry-with-Feedback loop dispatches, PRD #17 Slice 2).

    Always returns a parsed value on success — empty text is reclassified
    as ``StructuredOutputError`` upstream so executors only need one
    error path for "no usable structured output".
    """
    response, value = await classified_run(
        agent,
        trigger,
        response_format=response_format,
        transient_retry_cap=iteration_ctx.policy.stop_conditions.transient_retry_cap,
    )
    _record_usage(iteration_ctx, response)
    return value


async def _run_role_with_schema_retry[RoleResponse: BaseModel](
    *,
    build_agent: Callable[[str], Agent],
    trigger: str,
    response_format: type[RoleResponse],
    iteration_ctx: IterationContext,
    role_reason: RoleMalformedReason,
) -> RoleResponse | AbandonSignal:
    """Drive a non-proposer role's bounded schema-retry loop.

    On :class:`StructuredOutputError`, rebuild the agent with the validation
    error appended as Feedback (via the ``build_agent`` closure) and try
    again up to ``policy.stop_conditions.schema_retry_cap`` times. On
    exhaustion, emit an :class:`AbandonSignal` carrying a
    :class:`RoleMalformedPayload` whose ``reason`` discriminator selects the
    appropriate ``CLO-Abandoned`` trailer.

    Transient infrastructure failures (``TransientCallError`` raised by
    ``classified_run``) propagate up — those halt the chain, not the role
    (PRD #17 Slice 1).
    """

    async def run_agent(feedback: str) -> RoleResponse:
        agent = build_agent(feedback)
        return await _run_role_agent(
            agent,
            trigger,
            response_format=response_format,
            iteration_ctx=iteration_ctx,
        )

    outcome = await run_role_loop(
        run_agent=run_agent,
        checks=(),
        schema_name=response_format.__name__,
        retry_cap=iteration_ctx.policy.stop_conditions.schema_retry_cap,
    )
    if isinstance(outcome, RoleSchemaBurnout):
        return AbandonSignal(
            envelope=RoleMalformedPayload(
                reason=role_reason,
                last_raw_output=outcome.last_raw_output,
                # The legacy counter incremented before the final raise, so
                # cap=2 → retry_count=2 on the envelope. ``attempts_used``
                # in the new loop counts the total attempts including the
                # final failure; subtract one for parity.
                retry_count=outcome.attempts_used - 1,
            ),
        )
    # Schema-only roles register zero checks, so RoleCheckBurnout cannot
    # arise. The assert narrows the union for mypy and guards the invariant.
    assert isinstance(outcome, RolePassed)
    return outcome.result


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
    msg: IterationInput, ctx: WorkflowContext[PlanResult | AbandonSignal]
) -> None:
    iteration_ctx = store_iteration_context(ctx, msg)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    dynamic_prompt = _build_experiment_planner_prompt(iteration_ctx)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    role: AgentRole = "experiment_planner"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider_for_planner(iteration_ctx, msg)

    from agent_framework import ContextProvider as _ContextProvider

    base_providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        base_providers.append(adapter_provider)

    def build_agent(feedback: str) -> Agent:
        providers = list(base_providers)
        if feedback:
            providers.append(IterationContextProvider(feedback))
        return create_experiment_planner_agent(
            deployment,
            skills,
            context_providers=[CompositeContextProvider(providers)],
            addendum=addendum,
        )

    outcome = await _run_role_with_schema_retry(
        build_agent=build_agent,
        trigger="Propose the next experiment.",
        response_format=ExperimentPlan,
        iteration_ctx=iteration_ctx,
        role_reason="planner_malformed",
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.send_message(outcome)
        ctx.set_state(_REPAIR_ATTEMPTS_KEY, 0)
        return

    plan = outcome
    raw_plan_result = PlanResult(
        experiment_plan=plan,
        stop_recommendation=plan.stop_recommendation,
        stop_reason=plan.stop_reason or "",
    )
    processed = adapter.post_process(role, iteration_ctx, raw_plan_result)  # type: ignore[arg-type]
    plan_result = cast(PlanResult, processed)

    ctx.set_state(_PLAN_STATE_KEY, plan_result.experiment_plan)
    ctx.set_state(_REPAIR_ATTEMPTS_KEY, 0)

    await ctx.send_message(plan_result)


@executor(id="patch_proposer")
async def patch_proposer_executor(
    msg: PlanResult | RepairRequest,
    ctx: WorkflowContext[ProposerOutput | AbandonSignal],
) -> None:
    """Proposer Role: agent.run → mechanical → adapter.proposer_check → retry → burnout.

    Two inbound edges land here: :class:`PlanResult` from the planner on a
    fresh iteration, and :class:`RepairRequest` from the failure evaluator
    on a repair attempt. The proposer dispatches on the message type — no
    optional fields, no state-slot rehydration.

    The Check stage (PRD #16 Slice 4) runs inline here — there is no separate
    validator executor. The bounded-retry state machine lives in
    :mod:`clo.core.proposer_role_loop`; this executor wires it to the agent
    factory, mechanical pre-check, and the adapter's umbrella hook.

    A :class:`clo.llm.TransientCallError` raised from
    ``adapter.proposer_check`` (the critic LLM) is intentionally caught and
    converted to Feedback prose rather than halting the chain (PRD #17
    Slice 3). The critic is advisory; a flake there should not kill an
    otherwise-healthy proposer loop. The proposer agent's own transient
    errors (raised from ``classified_run`` inside ``_run_proposer``) do
    halt the chain — that is the model actually producing the patch under
    review, so its repeated failure is a meaningful infra signal.
    """
    if isinstance(msg, PlanResult) and msg.stop_recommendation:
        await ctx.send_message(ProposerOutput(validation_failure=["stop_recommended"]))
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
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    role: AgentRole = "patch_proposer"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider_for_proposer(iteration_ctx, msg)

    from agent_framework import ContextProvider as _ContextProvider

    base_providers: list[_ContextProvider] = [
        IterationContextProvider(_build_patch_proposer_prompt(plan))
    ]

    # Repair-loopback: every repair-direction the failure evaluator has tried
    # so far rides on the RepairRequest itself. The proposer reads them
    # straight off the edge — no state-bag handoff (PRD #16 Slice 3,
    # ADR-0001 edges-carry-data).
    if isinstance(msg, RepairRequest):
        analysis = msg.failure_analysis
        repair_direction = analysis.repair_direction or analysis.diagnosis
        base_providers.append(
            RepairContextProvider(
                original_plan=(f"Hypothesis: {plan.hypothesis}\nStrategy: {plan.change_strategy}"),
                repair_direction=repair_direction,
                prior_repair_attempts=list(msg.prior_repair_attempts),
            )
        )

    if adapter_provider is not None:
        base_providers.append(adapter_provider)

    async def _run_proposer(feedback: str) -> ProposerResult:
        # Reconstruct the agent on each attempt so feedback enters as a fresh
        # context provider — the agent framework treats instructions as
        # accumulating state across calls within a single agent.
        #
        # ``_run_role_agent`` raises ``StructuredOutputError`` when the model
        # produces unparseable output (PRD #17 Slice 2); the proposer-role
        # loop catches that and folds it into a Feedback retry, so this
        # closure does not handle the error itself.
        providers = list(base_providers)
        if feedback:
            providers.append(IterationContextProvider(_format_proposer_feedback(feedback)))
        agent = create_patch_proposer_agent(
            deployment,
            skills,
            context_providers=[CompositeContextProvider(providers)],
            addendum=addendum,
        )
        return await _run_role_agent(
            agent,
            "Implement the experiment plan.",
            response_format=ProposerResult,
            iteration_ctx=iteration_ctx,
        )

    def _run_mechanical_check() -> list[str]:
        return _mechanical_precheck(iteration_ctx)

    async def _run_adapter_check(plan: ExperimentPlan, prior_failed_attempts: int) -> str | None:
        try:
            diff_text = get_diff_text(
                cwd=iteration_ctx.worktree_path,
                baseline=iteration_ctx.baseline_ref,
            )
        except Exception as e:
            return f"Could not read diff for adapter Check: {e}"
        # Critic-LLM transient exemption (PRD #17 Slice 3): a transient
        # infrastructure failure inside the adapter's proposer-critic is
        # advisory — convert it to Feedback prose rather than halting the
        # chain. The proposer agent's own ``classified_run`` (in
        # ``_run_proposer`` above) is unaffected and still halts on
        # transient burnout, since that is the model actually producing the
        # patch under review.
        try:
            return adapter.proposer_check(diff_text, iteration_ctx, plan, prior_failed_attempts)
        except TransientCallError as e:
            return (
                f"The proposer-critic could not complete due to a transient LLM failure ({e}). "
                "Consider whether the change is unusually large or whether to simplify before "
                "re-running."
            )

    outcome = await run_proposer_role_loop(
        ProposerLoopInputs(
            run_proposer=_run_proposer,
            run_mechanical_check=_run_mechanical_check,
            run_adapter_check=_run_adapter_check,
        ),
        plan,
        retry_cap=iteration_ctx.policy.stop_conditions.proposer_check_retry_cap,
    )

    if isinstance(outcome, ProposerCheckBurnout):
        if outcome.reason == "schema_failed":
            # Proposer agent never produced parseable output across the
            # retry budget. Dispatch as the unified malformed envelope so
            # the abandoned commit, memory marker, and CLO-Abandoned
            # trailer match the other roles' schema-burnout shape (PRD #17
            # Slice 2).
            await ctx.send_message(
                AbandonSignal(
                    envelope=RoleMalformedPayload(
                        reason="proposer_malformed",
                        last_raw_output=outcome.last_raw_output,
                        retry_count=outcome.attempts_used,
                    )
                )
            )
            return
        envelope = ProposerCheckBurnoutPayload(
            llm_prose=outcome.final_feedback,
            proposer_attempts=outcome.attempts_used,
        )
        await ctx.send_message(AbandonSignal(envelope=envelope))
        return

    assert isinstance(outcome, ProposerCheckPassed)
    raw_proposer_output = ProposerOutput(proposer_result=outcome.proposer_result)
    processed = adapter.post_process(role, iteration_ctx, raw_proposer_output)  # type: ignore[arg-type]
    await ctx.send_message(cast(ProposerOutput, processed))


def _format_proposer_feedback(feedback: str) -> str:
    """Wrap critic / mechanical feedback as a proposer-facing instruction."""
    return (
        "FEEDBACK from the Check stage on your last attempt — fix these "
        "concerns and try again:\n\n" + feedback
    )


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

    adapter_objections = adapter.proposer_precheck(diff_text, iteration_ctx)
    errors.extend(f"adapter.proposer_precheck: {o.message}" for o in adapter_objections)

    return errors


@executor(id="runner")
async def runner_executor(msg: ProposerOutput, ctx: WorkflowContext[RunOutput]) -> None:
    """Execute the plugin against the worktree the proposer just edited.

    The proposer Role's Check stage runs inline within ``patch_proposer_executor``
    (PRD #16 Slice 4); a ProposerOutput message means the patch passed Check.
    Burnout is emitted by the proposer as ``AbandonSignal`` and routed
    straight to memory_summarizer — it never reaches the runner.
    """
    if msg.validation_failure or msg.proposer_result is None:
        await ctx.send_message(
            RunOutput(
                validation_failure=msg.validation_failure or ["no_patch"],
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
    msg: EvalOutput, ctx: WorkflowContext[SuccessEvalOutput | AbandonSignal]
) -> None:
    iteration_ctx = get_iteration_context(ctx)

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = _build_success_evaluator_prompt(msg, iteration_ctx, plan)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    role: AgentRole = "success_evaluator"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider_for_success_evaluator(iteration_ctx, msg)

    from agent_framework import ContextProvider as _ContextProvider

    base_providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        base_providers.append(adapter_provider)

    def build_agent(feedback: str) -> Agent:
        providers = list(base_providers)
        if feedback:
            providers.append(IterationContextProvider(feedback))
        return create_success_evaluator_agent(
            deployment,
            skills,
            context_providers=[CompositeContextProvider(providers)],
            addendum=addendum,
        )

    outcome = await _run_role_with_schema_retry(
        build_agent=build_agent,
        trigger="Evaluate this successful run.",
        response_format=SuccessAnalysis,
        iteration_ctx=iteration_ctx,
        role_reason="success_evaluator_malformed",
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.send_message(outcome)
        return

    raw_output = SuccessEvalOutput(
        success_analysis=outcome,
        proposer_result=msg.proposer_result,
        evaluation_result=msg.evaluation_result,
    )
    processed = adapter.post_process(role, iteration_ctx, raw_output)  # type: ignore[arg-type]
    await ctx.send_message(processed)  # type: ignore[arg-type]


@executor(id="failure_evaluator")
async def failure_evaluator_executor(
    msg: RouterOutput,
    ctx: WorkflowContext[FailureEvalOutput | RepairRequest | AbandonSignal],
) -> None:
    iteration_ctx = get_iteration_context(ctx)

    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    repair_history: list[str] = ctx.get_state(_FAILURE_EVAL_REPAIR_HISTORY_KEY) or []
    repair_cap: int = iteration_ctx.policy.stop_conditions.repair_attempts_cap

    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = _build_failure_evaluator_prompt(msg, iteration_ctx, repair_history, plan)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    role: AgentRole = "failure_evaluator"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider_for_failure_evaluator(iteration_ctx, msg)

    from agent_framework import ContextProvider as _ContextProvider

    base_providers: list[_ContextProvider] = [IterationContextProvider(dynamic_prompt)]
    if adapter_provider is not None:
        base_providers.append(adapter_provider)

    def build_agent(feedback: str) -> Agent:
        providers = list(base_providers)
        if feedback:
            providers.append(IterationContextProvider(feedback))
        return create_failure_evaluator_agent(
            deployment,
            skills,
            context_providers=[CompositeContextProvider(providers)],
            addendum=addendum,
        )

    outcome = await _run_role_with_schema_retry(
        build_agent=build_agent,
        trigger="Diagnose this failure.",
        response_format=FailureAnalysis,
        iteration_ctx=iteration_ctx,
        role_reason="failure_evaluator_malformed",
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.send_message(outcome)
        return

    raw_output = FailureEvalOutput(
        failure_analysis=outcome,
        proposer_result=msg.proposer_result,
        runner_output=msg.runner_output,
    )
    processed = adapter.post_process(role, iteration_ctx, raw_output)  # type: ignore[arg-type]
    failure_eval = cast(FailureEvalOutput, processed)

    if failure_eval.failure_analysis.repair_target == "repair" and repair_attempts >= repair_cap:
        # Repair-burnout: abandon iteration rather than commit a forced revise.
        await ctx.send_message(
            AbandonSignal(
                envelope=RepairBurnoutPayload(
                    final_failure=failure_eval.failure_analysis,
                    repair_attempts=repair_attempts,
                ),
            )
        )
        return

    if failure_eval.failure_analysis.repair_target == "repair" and repair_attempts < repair_cap:
        # Repair path: loop back to patch_proposer with a typed RepairRequest.
        # The proposer reads the analysis + every prior repair-direction
        # straight off the edge — no state-bag handoff (PRD #16 Slice 3,
        # ADR-0001 edges-carry-data). The accumulator slot below is private
        # to this executor; the proposer never touches it.
        repair_direction = (
            failure_eval.failure_analysis.repair_direction
            or failure_eval.failure_analysis.diagnosis
        )
        prior_repair_attempts = list(repair_history)
        repair_history = [*prior_repair_attempts, repair_direction]
        repair_attempts += 1
        ctx.set_state(_REPAIR_ATTEMPTS_KEY, repair_attempts)
        ctx.set_state(_FAILURE_EVAL_REPAIR_HISTORY_KEY, repair_history)

        stored_plan: ExperimentPlan | None = ctx.get_state(_PLAN_STATE_KEY)
        if stored_plan is None:
            stored_plan = ExperimentPlan(hypothesis="Unknown — plan state lost")

        await ctx.send_message(
            RepairRequest(
                experiment_plan=stored_plan,
                failure_analysis=failure_eval.failure_analysis,
                prior_repair_attempts=prior_repair_attempts,
            )
        )
        return

    # Revise path or burnout: send FailureEvalOutput to memory_summarizer
    await ctx.send_message(failure_eval)


def _build_memory_summarizer_prompt(
    msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
    iteration_ctx: IterationContext,
    plan: ExperimentPlan,
) -> str:
    """Render the per-outcome user-prompt for the memory_summarizer agent.

    The outcome (success/revise/abandoned) is implicit in ``msg``'s type and
    in the rendered prompt's contents — there is no separate per-outcome
    context-provider class. A single :class:`IterationContextProvider`
    wraps whichever string this returns.
    """
    direction = iteration_ctx.policy.objective.direction.value
    primary_metric = iteration_ctx.policy.objective.primary_metric

    if isinstance(msg, SuccessEvalOutput):
        proposer = msg.proposer_result
        return _MEMORY_SUCCESS_USER_TMPL.format_map(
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

    if isinstance(msg, FailureEvalOutput):
        proposer = msg.proposer_result
        analysis = msg.failure_analysis
        return _MEMORY_REVISE_USER_TMPL.format_map(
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

    # AbandonSignal — derive a free-prose diagnosis from the typed envelope.
    return _MEMORY_ABANDONED_USER_TMPL.format_map(
        {
            "reason": msg.envelope.reason,
            "diagnosis": _envelope_diagnosis(msg.envelope) or "(no diagnosis)",
        }
    )


def _envelope_diagnosis(envelope: AbandonedEnvelope) -> str:
    """Render an abandon envelope as the free-prose ``diagnosis`` field that
    the memory-summarizer prompt and the deterministic fallback marker use.

    Each variant of the discriminated union owns slightly different fields;
    this helper centralizes that rendering so callers never reach into the
    union directly.
    """
    if isinstance(envelope, ProposerCheckBurnoutPayload):
        return envelope.llm_prose
    if isinstance(envelope, RepairBurnoutPayload):
        return envelope.final_failure.diagnosis
    if isinstance(envelope, RoleMalformedPayload):
        snippet = envelope.last_raw_output[:200].replace("\n", " ").strip()
        return (
            f"{envelope.reason}: no parseable output (raw: {snippet})"
            if snippet
            else f"{envelope.reason}: no parseable output."
        )
    return ""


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
    reason = msg.envelope.reason
    diagnosis = _envelope_diagnosis(msg.envelope)
    return MemoryUpdate(
        failed_directions=[
            FailedDirection(
                title=f"[abandoned: {reason}]",
                body=diagnosis or "(no diagnosis)",
                reason=reason,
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
    """Invoke the memory_summarizer agent with schema-retry; ``None`` on burnout.

    Memory summarization runs as the iteration's tail step — the experiment
    outcome is already decided when we get here, so a malformed summarizer
    response cannot meaningfully abandon the iteration. The schema-retry
    helper is still wired (free retry on a fresh transient mis-format), but
    on burnout we return ``None`` so the caller falls back to the
    deterministic ``_fallback_memory_update`` rather than dispatching an
    AbandonSignal.
    """
    deployment = iteration_ctx.policy.optimizer.deployment
    skills = _build_analysis_skills(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    prompt = _build_memory_summarizer_prompt(msg, iteration_ctx, plan)

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    role: AgentRole = "memory_summarizer"
    addendum = adapter.prompt_fragment(role)
    adapter_provider = adapter.context_provider_for_memory_summarizer(iteration_ctx, msg)

    from agent_framework import ContextProvider as _ContextProvider

    base_providers: list[_ContextProvider] = [IterationContextProvider(prompt)]
    if adapter_provider is not None:
        base_providers.append(adapter_provider)

    def build_agent(feedback: str) -> Agent:
        providers = list(base_providers)
        if feedback:
            providers.append(IterationContextProvider(feedback))
        return create_memory_summarizer_agent(
            deployment,
            skills,
            context_providers=[CompositeContextProvider(providers)],
            addendum=addendum,
        )

    outcome = await _run_role_with_schema_retry(
        build_agent=build_agent,
        trigger="Summarize this iteration into a memory update.",
        response_format=MemoryUpdate,
        iteration_ctx=iteration_ctx,
        role_reason="memory_summarizer_malformed",
    )
    if isinstance(outcome, AbandonSignal):
        return None
    processed = adapter.post_process(role, iteration_ctx, outcome)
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

    # Run the LLM summarizer; fall back to a deterministic update if its
    # schema-retry loop burns out. Transient infrastructure failures
    # (TransientCallError) propagate to the run loop so a network burst
    # halts the chain instead of silently producing a deterministic
    # fallback memory update (PRD #17 Slice 1).
    mem_update = await _run_memory_summarizer_agent(msg, iteration_ctx, ctx)
    if mem_update is None:
        mem_update = _fallback_memory_update(msg, record_hypothesis)

    if isinstance(msg, AbandonSignal):
        mem_update = _ensure_abandoned_marker(
            mem_update, msg.envelope.reason, _envelope_diagnosis(msg.envelope)
        )
        await ctx.yield_output(
            IterationOutput(
                kind="abandoned",
                memory_update=mem_update,
                abandon_envelope=msg.envelope,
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
