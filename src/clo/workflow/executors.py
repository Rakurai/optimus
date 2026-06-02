"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  experiment_planner -> patch_proposer -> runner -> result_router
    -> (success) evaluation -> success_evaluator -> memory_summarizer
    -> (failure) failure_evaluator -> patch_proposer (repair, up to cap) or memory_summarizer (revise)

The planner runs at iteration start; success_evaluator and failure_evaluator produce the
commit envelope directly. Tests mock at the LLM boundary
(``clo.role_runner.get_openai_client``, per ADR-0003 + ADR-0006).

Per ADR-0006 (#38), no ``agent_framework.Agent`` construction lives in this
module. Each Role's executor resolves an ``adapter.role_runner(role)``,
builds its instructions + dynamic-prompt strings framework-side, and
hands them to ``runner.run_role(...)`` from inside the shared
:func:`clo.core.role_loop.run_role_loop` machine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from agent_framework import WorkflowContext, executor
from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from agent_framework import ContextProvider

    from clo.role_runner import RoleRunner, SkillSpec

from clo.adapters.base import AgentRole, PlatformAdapter
from clo.agents.context import RepairContextProvider
from clo.agents.factory import load_role_instructions
from clo.agents.prompts import (
    build_failure_evaluator_prompt,
    build_memory_summarizer_prompt,
    build_patch_proposer_prompt,
    build_success_evaluator_prompt,
    envelope_diagnosis,
    format_proposer_feedback,
)
from clo.core.abandon_envelope import (
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
    RoleMalformedReason,
)
from clo.core.git_ops import experiment_branch_name, get_diff_stat, get_diff_text
from clo.core.proposer_precheck import check_surface_compliance, check_syntax
from clo.core.role_loop import (
    RoleCheckBurnout,
    RolePassed,
    RoleSchemaBurnout,
    run_role_loop,
)
from clo.core.role_spec import drive_role
from clo.llm import TransientCallError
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
from clo.models.role_spec import RoleSpec
from clo.role_runner import reconcile_skills
from clo.skills.history_explorer import build_history_explorer_specs
from clo.skills.memory_reader import build_memory_reader_specs
from clo.skills.patch_validator import build_patch_validator_specs
from clo.skills.patch_writer import build_patch_writer_specs
from clo.skills.surface_reader import build_surface_reader_specs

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


# ----------------------------------------------------------------------
# Seam helpers (ADR-0006).
# ----------------------------------------------------------------------


async def _resolve_provider_text(
    extra_providers: Sequence[ContextProvider],
) -> str:
    """Resolve adapter-supplied :class:`ContextProvider` instances to text.

    The runner crosses two strings only — ``instructions`` and
    ``dynamic_prompt``. Adapter-supplied providers contribute by appending
    to ``context.instructions`` in their ``before_run`` hook; we drive
    them against a stub context here so the seam stays string-typed.
    """

    class _StubContext:
        def __init__(self) -> None:
            self.instructions: list[str] | None = None

    parts: list[str] = []
    for provider in extra_providers:
        stub = _StubContext()
        try:
            await provider.before_run(
                agent=cast(Any, None),
                session=cast(Any, None),
                context=cast(Any, stub),
                state={},
            )
        except Exception:
            # Adapter-supplied providers are advisory; a failure here must
            # not halt the chain.
            continue
        if stub.instructions:
            parts.extend(stub.instructions)
    return "\n\n".join(parts)


def _resolve_runner(adapter: PlatformAdapter, role: AgentRole) -> RoleRunner:
    """Resolve the per-Role runner; cached on the adapter instance."""
    return adapter.role_runner(role)


def _build_role_invoker[T: BaseModel](
    *,
    role: AgentRole,
    runner: RoleRunner,
    base_dynamic_prompt: str,
    base_provider_text: str,
    skills: Sequence[SkillSpec],
    response_format: type[T],
    iteration_ctx: IterationContext,
    trigger: str,
    feedback_formatter: Callable[[str], str] | None = None,
) -> Callable[[str], Awaitable[T]]:
    """Build the ``run_agent(feedback) -> T`` callable for a Role's loop.

    The framework-floor instructions (Role base prompt + adapter addendum)
    and the per-iteration dynamic-prompt content are pre-resolved into
    plain strings before crossing the runner seam (ADR-0006). On retry,
    the Check-stage Feedback is appended to the dynamic prompt.

    Skills cross as :class:`SkillSpec` instances after a chain-start
    reconciliation pass against ``runner.supported_harness_aliases``.
    """
    instructions = load_role_instructions(role)
    addendum = cast(PlatformAdapter, iteration_ctx.adapter).prompt_fragment(role)
    if addendum:
        instructions = f"{instructions}\n\n{addendum}"

    reconciled = reconcile_skills(skills, runner, role=role)

    parts = [base_dynamic_prompt, base_provider_text, trigger]
    composed = "\n\n".join(p for p in parts if p)

    async def run_agent(feedback: str) -> T:
        prompt = composed
        if feedback:
            text = feedback_formatter(feedback) if feedback_formatter else feedback
            prompt = f"{prompt}\n\n{text}"
        return await runner.run_role(
            instructions=instructions,
            dynamic_prompt=prompt,
            skills=reconciled,
            response_format=response_format,
            ctx=iteration_ctx,
        )

    return run_agent


async def _drive_schema_only_role[T: BaseModel](
    *,
    run_agent: Callable[[str], Awaitable[T]],
    iteration_ctx: IterationContext,
    response_format: type[T],
    role_reason: RoleMalformedReason,
) -> T | AbandonSignal:
    """Drive a non-proposer Role's loop and translate burnout to AbandonSignal.

    Non-proposer Roles register no Check stages; they only ever see schema
    burnout (raised by the runner on its own retry-cap exhaustion). The
    framework loop converts that into a single :class:`RoleSchemaBurnout`
    terminal we map to a role-tagged :class:`AbandonSignal`.

    Transient infrastructure failures raised by the runner propagate up —
    those halt the chain (PRD #17 Slice 1).
    """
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
                # The runner exhausted its own ``schema_retry_cap`` budget;
                # surface that count on the envelope for parity with the
                # legacy retry_count semantics.
                retry_count=iteration_ctx.policy.stop_conditions.schema_retry_cap,
            ),
        )
    assert isinstance(outcome, RolePassed)
    return outcome.result


def _build_analysis_skill_specs(iteration_ctx: IterationContext) -> list[SkillSpec]:
    branch = experiment_branch_name(iteration_ctx.run_id)
    specs: list[SkillSpec] = []
    specs.extend(
        build_history_explorer_specs(
            branch=branch,
            repo_path=iteration_ctx.repo_path,
            policy=iteration_ctx.policy,
        )
    )
    specs.extend(build_memory_reader_specs(repo_path=iteration_ctx.repo_path))
    return specs


# ----------------------------------------------------------------------
# Executors.
# ----------------------------------------------------------------------


async def run_role_executor(
    spec: RoleSpec,
    msg: object,
    ctx: WorkflowContext[Any, Any],
    iteration_ctx: IterationContext,
) -> object:
    """Drive ``spec`` and emit its outcome over the workflow edge.

    A thin wrapper around :func:`~clo.core.role_spec.drive_role` for
    Roles whose executor body is purely "drive the spec and forward the
    result." :class:`AbandonSignal` outcomes route to the next executor
    by the same ``send_message`` channel as the success-path message —
    the workflow graph's typed edge predicates dispatch on the message
    type.

    Returns the ``drive_role`` outcome so callers that need to inspect
    it post-emission (e.g. for additional state-bag bookkeeping) can do
    so without re-running the Role.
    """
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    extra_provider_text = await _resolve_adapter_provider_text(
        adapter, cast(AgentRole, spec.role), iteration_ctx, msg
    )
    outcome = await drive_role(
        spec,
        msg,
        iteration_ctx,
        extra_provider_text=extra_provider_text,
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.send_message(outcome)
        return outcome
    emit = spec.output_builder(outcome, iteration_ctx)
    processed = adapter.post_process(spec.role, iteration_ctx, emit)
    await ctx.send_message(processed)
    return outcome


async def _resolve_adapter_provider_text(
    adapter: PlatformAdapter,
    role: AgentRole,
    iteration_ctx: IterationContext,
    msg: object,
) -> str:
    """Resolve the adapter's per-Role :class:`ContextProvider` to text.

    The five ``context_provider_for_*`` adapter methods stay role-
    enumerated until the Protocol-collapse slice lands; this helper
    dispatches on ``role`` so each :func:`run_role_executor` call site
    stays uniform.
    """
    # ``msg`` flows through to the adapter as the typed inbound-edge
    # message; each branch's cast asserts the contract enumerated in the
    # ``context_provider_for_*`` Protocol method.
    provider: ContextProvider | None = None
    if role == "experiment_planner":
        provider = adapter.context_provider_for_planner(iteration_ctx, cast(IterationInput, msg))
    elif role == "patch_proposer":
        provider = adapter.context_provider_for_proposer(
            iteration_ctx, cast("PlanResult | RepairRequest", msg)
        )
    elif role == "success_evaluator":
        provider = adapter.context_provider_for_success_evaluator(
            iteration_ctx, cast(EvalOutput, msg)
        )
    elif role == "failure_evaluator":
        provider = adapter.context_provider_for_failure_evaluator(
            iteration_ctx, cast(RouterOutput, msg)
        )
    elif role == "memory_summarizer":
        provider = adapter.context_provider_for_memory_summarizer(
            iteration_ctx,
            cast("SuccessEvalOutput | FailureEvalOutput | AbandonSignal", msg),
        )
    return await _resolve_provider_text([provider] if provider is not None else [])


@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: IterationInput, ctx: WorkflowContext[PlanResult | AbandonSignal]
) -> None:
    """Thin shell over :func:`run_role_executor` (PRD #41 / ADR-0009).

    Planner schema burnout raises :class:`~clo.core.role_spec.RoleHalt`
    inside :func:`drive_role` and bubbles past the workflow boundary up
    to the run loop; the executor never sees an ``AbandonSignal`` from
    a malformed planner, only the rare adapter-side burnout.
    """
    iteration_ctx = store_iteration_context(ctx, msg)
    ctx.set_state(_REPAIR_ATTEMPTS_KEY, 0)

    from clo.workflow.role_specs import PLANNER_SPEC

    outcome = await run_role_executor(PLANNER_SPEC, msg, ctx, iteration_ctx)
    if isinstance(outcome, AbandonSignal):
        return
    # Downstream executors read the plan back from the state-bag slot;
    # store the parsed value (post-processing mutates the emitted
    # PlanResult, which is what other executors observe via the edge).
    ctx.set_state(_PLAN_STATE_KEY, outcome)


@executor(id="patch_proposer")
async def patch_proposer_executor(
    msg: PlanResult | RepairRequest,
    ctx: WorkflowContext[ProposerOutput | AbandonSignal],
) -> None:
    """Proposer Role: runner.run_role → mechanical → adapter.proposer_check → retry → burnout.

    Two inbound edges land here: :class:`PlanResult` from the planner on a
    fresh iteration, and :class:`RepairRequest` from the failure evaluator
    on a repair attempt. The proposer dispatches on the message type — no
    optional fields, no state-slot rehydration.

    The Check stage (PRD #16 Slice 4) runs inline here — there is no separate
    validator executor. The bounded-retry state machine lives in
    :mod:`clo.core.role_loop` (the same one every other Role uses); this
    executor wires its two Check stages — the framework-floor mechanical
    pre-check and the adapter's umbrella ``proposer_check`` hook — directly
    into the call.

    A :class:`clo.llm.TransientCallError` raised from
    ``adapter.proposer_check`` (the critic LLM) is intentionally caught and
    converted to Feedback prose rather than halting the chain (PRD #17
    Slice 3). The proposer agent's own transient errors (raised from inside
    the runner's ``classified_run``) do halt the chain — that is the model
    actually producing the patch under review, so its repeated failure is a
    meaningful infra signal.
    """
    if isinstance(msg, PlanResult) and msg.stop_recommendation:
        await ctx.send_message(ProposerOutput(validation_failure=["stop_recommended"]))
        return

    iteration_ctx = get_iteration_context(ctx)
    plan = msg.experiment_plan
    role: AgentRole = "patch_proposer"

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    runner = _resolve_runner(adapter, role)

    skills: list[SkillSpec] = []
    skills.extend(
        build_surface_reader_specs(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
        )
    )
    skills.extend(
        build_patch_writer_specs(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
        )
    )
    skills.extend(
        build_patch_validator_specs(
            worktree_path=iteration_ctx.worktree_path,
            manifest=iteration_ctx.manifest,
            baseline_ref=iteration_ctx.baseline_ref,
        )
    )

    base_dynamic = build_patch_proposer_prompt(plan)

    # Repair-loopback: every repair-direction the failure evaluator has tried
    # so far rides on the RepairRequest itself. The proposer reads them
    # straight off the edge — no state-bag handoff (PRD #16 Slice 3,
    # ADR-0001 edges-carry-data).
    repair_provider: RepairContextProvider | None = None
    if isinstance(msg, RepairRequest):
        analysis = msg.failure_analysis
        repair_direction = analysis.repair_direction or analysis.diagnosis
        repair_provider = RepairContextProvider(
            original_plan=(f"Hypothesis: {plan.hypothesis}\nStrategy: {plan.change_strategy}"),
            repair_direction=repair_direction,
            prior_repair_attempts=list(msg.prior_repair_attempts),
        )

    adapter_provider = adapter.context_provider_for_proposer(iteration_ctx, msg)
    extras: list[ContextProvider] = []
    if repair_provider is not None:
        extras.append(repair_provider)
    if adapter_provider is not None:
        extras.append(adapter_provider)
    provider_text = await _resolve_provider_text(extras)

    run_agent = _build_role_invoker(
        role=role,
        runner=runner,
        base_dynamic_prompt=base_dynamic,
        base_provider_text=provider_text,
        skills=skills,
        response_format=ProposerResult,
        iteration_ctx=iteration_ctx,
        trigger="Implement the experiment plan.",
        feedback_formatter=format_proposer_feedback,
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
        # chain. The proposer's own runner call is unaffected and still
        # halts on transient burnout, since that is the model actually
        # producing the patch under review.
        try:
            return adapter.proposer_check(diff_text, iteration_ctx, plan, prior_failed_attempts)
        except TransientCallError as e:
            return (
                f"The proposer-critic could not complete due to a transient LLM failure ({e}). "
                "Consider whether the change is unusually large or whether to simplify before "
                "re-running."
            )

    async def _mechanical_stage(_result: ProposerResult, _prior: int) -> str | None:
        errors = _run_mechanical_check()
        if not errors:
            return None
        return "Mechanical validation failed:\n" + "\n".join(f"- {e}" for e in errors)

    async def _adapter_stage(_result: ProposerResult, prior_failed: int) -> str | None:
        return await _run_adapter_check(plan, prior_failed)

    outcome = await run_role_loop(
        run_agent=run_agent,
        checks=(_mechanical_stage, _adapter_stage),
        schema_name=ProposerResult.__name__,
        retry_cap=iteration_ctx.policy.stop_conditions.proposer_check_retry_cap,
    )

    if isinstance(outcome, RoleSchemaBurnout):
        # Runner exhausted its own schema-retry budget. Dispatch as the
        # unified malformed envelope so the abandoned commit, memory
        # marker, and CLO-Abandoned trailer match the other roles' shape.
        await ctx.send_message(
            AbandonSignal(
                envelope=RoleMalformedPayload(
                    reason="proposer_malformed",
                    last_raw_output=outcome.last_raw_output,
                    retry_count=iteration_ctx.policy.stop_conditions.schema_retry_cap,
                )
            )
        )
        return

    if isinstance(outcome, RoleCheckBurnout):
        # Mechanical or critic feedback never cleared. The patch is on disk
        # but failed Check; surface as the operator-facing model-quality
        # bucket (proposer_check_burnout) carrying the final feedback prose.
        envelope = ProposerCheckBurnoutPayload(
            llm_prose=outcome.final_feedback,
            proposer_attempts=outcome.attempts_used,
        )
        await ctx.send_message(AbandonSignal(envelope=envelope))
        return

    assert isinstance(outcome, RolePassed)
    raw_proposer_output = ProposerOutput(proposer_result=outcome.result)
    processed = adapter.post_process(role, iteration_ctx, raw_proposer_output)  # type: ignore[arg-type]
    await ctx.send_message(cast(ProposerOutput, processed))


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
    role: AgentRole = "success_evaluator"

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    runner = _resolve_runner(adapter, role)

    skills = _build_analysis_skill_specs(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = build_success_evaluator_prompt(msg, iteration_ctx, plan)
    adapter_provider = adapter.context_provider_for_success_evaluator(iteration_ctx, msg)
    provider_text = await _resolve_provider_text(
        [adapter_provider] if adapter_provider is not None else []
    )

    run_agent = _build_role_invoker(
        role=role,
        runner=runner,
        base_dynamic_prompt=dynamic_prompt,
        base_provider_text=provider_text,
        skills=skills,
        response_format=SuccessAnalysis,
        iteration_ctx=iteration_ctx,
        trigger="Evaluate this successful run.",
    )

    outcome = await _drive_schema_only_role(
        run_agent=run_agent,
        iteration_ctx=iteration_ctx,
        response_format=SuccessAnalysis,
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
    role: AgentRole = "failure_evaluator"

    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    repair_history: list[str] = ctx.get_state(_FAILURE_EVAL_REPAIR_HISTORY_KEY) or []
    repair_cap: int = iteration_ctx.policy.stop_conditions.repair_attempts_cap

    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    runner = _resolve_runner(adapter, role)

    skills = _build_analysis_skill_specs(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    dynamic_prompt = build_failure_evaluator_prompt(msg, iteration_ctx, repair_history, plan)
    adapter_provider = adapter.context_provider_for_failure_evaluator(iteration_ctx, msg)
    provider_text = await _resolve_provider_text(
        [adapter_provider] if adapter_provider is not None else []
    )

    run_agent = _build_role_invoker(
        role=role,
        runner=runner,
        base_dynamic_prompt=dynamic_prompt,
        base_provider_text=provider_text,
        skills=skills,
        response_format=FailureAnalysis,
        iteration_ctx=iteration_ctx,
        trigger="Diagnose this failure.",
    )

    outcome = await _drive_schema_only_role(
        run_agent=run_agent,
        iteration_ctx=iteration_ctx,
        response_format=FailureAnalysis,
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
    diagnosis = envelope_diagnosis(msg.envelope)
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
    role: AgentRole = "memory_summarizer"
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)
    runner = _resolve_runner(adapter, role)

    skills = _build_analysis_skill_specs(iteration_ctx)
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    prompt = build_memory_summarizer_prompt(msg, iteration_ctx, plan)
    adapter_provider = adapter.context_provider_for_memory_summarizer(iteration_ctx, msg)
    provider_text = await _resolve_provider_text(
        [adapter_provider] if adapter_provider is not None else []
    )

    run_agent = _build_role_invoker(
        role=role,
        runner=runner,
        base_dynamic_prompt=prompt,
        base_provider_text=provider_text,
        skills=skills,
        response_format=MemoryUpdate,
        iteration_ctx=iteration_ctx,
        trigger="Summarize this iteration into a memory update.",
    )

    outcome = await _drive_schema_only_role(
        run_agent=run_agent,
        iteration_ctx=iteration_ctx,
        response_format=MemoryUpdate,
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
            mem_update, msg.envelope.reason, envelope_diagnosis(msg.envelope)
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
