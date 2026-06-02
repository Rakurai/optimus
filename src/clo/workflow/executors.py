"""Workflow executors for the CLO optimization iteration.

Each executor is a node in the iteration workflow graph:
  experiment_planner -> patch_proposer -> runner -> result_router
    -> (success) evaluation -> success_evaluator (yields SuccessEvalOutput)
    -> (failure) failure_evaluator (yields FailureEvalOutput | AbandonSignal,
                                     or loops back to patch_proposer)

Per ADR-0010, the workflow yields one of three typed terminal messages
(``SuccessEvalOutput`` | ``FailureEvalOutput`` | ``AbandonSignal``)
directly from the executor that makes the final decision; there is no
convergence/merge node. The run loop owns record construction, memory
threading (ADR-0008), and commit.

Tests mock at the LLM boundary (``clo.role_runner.get_openai_client``,
per ADR-0003 + ADR-0006). Per ADR-0006 (#38), no ``agent_framework.Agent``
construction lives in this module — every Role goes through ``adapter.role_runner(role)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from agent_framework import WorkflowContext, executor

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_framework import ContextProvider

from dataclasses import replace

from clo.adapters.base import AgentRole, PlatformAdapter
from clo.agents.context import RepairContextProvider
from clo.core.abandon_envelope import RepairBurnoutPayload

# ``get_diff_stat`` / ``get_diff_text`` are imported as module-level
# attributes so the proposer spec's adapter-stage closure (and tests
# that monkey-patch the diff helpers) can reach them via attribute
# lookup on this module.
from clo.core.git_ops import get_diff_stat, get_diff_text
from clo.core.proposer_precheck import check_surface_compliance, check_syntax
from clo.core.role_spec import drive_role
from clo.messages import (
    AbandonSignal,
    EvalOutput,
    FailureEvalOutput,
    IterationInput,
    PlanResult,
    ProposerOutput,
    RepairRequest,
    RouterOutput,
    RunOutput,
    SuccessEvalOutput,
    get_iteration_context,
    store_iteration_context,
)
from clo.models.agents import ExperimentPlan
from clo.models.evaluation import ExecutionConfig
from clo.models.role_spec import RoleSpec

if TYPE_CHECKING:
    from clo.messages import IterationContext

_PLAN_STATE_KEY = "experiment_plan"
# Read by the run loop to populate ``ExperimentRecord.repair_attempts``
# at terminal time. Owned by ``patch_proposer_executor`` (initializes to
# zero) and ``failure_evaluator_executor`` (increments on each repair
# loopback).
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


# ----------------------------------------------------------------------
# Run helpers used by trivial executors.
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
    result."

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
    emit = spec.output_builder(outcome, msg, iteration_ctx)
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

    Dispatches on ``role`` so each :func:`run_role_executor` call site
    stays uniform. The four ``context_provider_for_*`` methods enumerate
    every Role that crosses the workflow boundary (ADR-0008 collapsed
    memory into the planner, so there is no memory-summarizer hook here).
    """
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
    return await _resolve_provider_text([provider] if provider is not None else [])


# ----------------------------------------------------------------------
# Executors.
# ----------------------------------------------------------------------


@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: IterationInput, ctx: WorkflowContext[PlanResult | AbandonSignal]
) -> None:
    """Thin shell over :func:`run_role_executor` (PRD #41 / ADR-0009).

    Planner schema burnout raises :class:`~clo.core.role_spec.RoleHalt`
    inside :func:`drive_role` and bubbles past the workflow boundary up
    to the run loop; the executor never sees an ``AbandonSignal`` from
    a malformed planner, only the rare adapter-side burnout.

    The default-adapter planner runner runs a deterministic memory
    pre-step before its LLM call (ADR-0008): it projects
    ``ctx.prior_terminal`` into ``lessons.md`` / ``failed_directions.md``
    so the next round of planning sees the prior outcome's notes.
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
    ctx: WorkflowContext[ProposerOutput, AbandonSignal],
) -> None:
    """Divergent executor: drive PROPOSER_SPEC and dispatch on its outcome.

    Two inbound edges land here: :class:`PlanResult` from the planner on a
    fresh iteration, and :class:`RepairRequest` from the failure evaluator
    on a repair attempt. The proposer dispatches on the message type — no
    optional fields, no state-slot rehydration.

    The Check stage (PRD #16 Slice 4) is owned by the spec — its
    ``checks_builder`` closes the framework-floor mechanical pre-check
    and the adapter's umbrella ``proposer_check`` hook over the
    iteration's plan. ``drive_role`` runs them through the shared
    :func:`run_role_loop` machine and maps Check / schema burnout to a
    typed :class:`AbandonSignal` envelope.

    On Check / schema burnout the executor yields the abandon terminal
    directly to the run loop (ADR-0010). On success it forwards a
    :class:`ProposerOutput` to the runner.
    """
    if isinstance(msg, PlanResult) and msg.stop_recommendation:
        await ctx.send_message(ProposerOutput(validation_failure=["stop_recommended"]))
        return

    iteration_ctx = get_iteration_context(ctx)
    plan = msg.experiment_plan
    role: AgentRole = "patch_proposer"
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)

    # Per-attempt context flows in as ``extra_provider_text`` alongside
    # the spec's prompt. The repair-loopback's original plan + repair
    # direction + prior repair attempts all ride on the typed
    # :class:`RepairRequest` edge (ADR-0001 edges-carry-data) — there is
    # no state-bag handoff.
    extras: list[ContextProvider] = []
    if isinstance(msg, RepairRequest):
        analysis = msg.failure_analysis
        repair_direction = analysis.repair_direction or analysis.diagnosis
        extras.append(
            RepairContextProvider(
                original_plan=f"Hypothesis: {plan.hypothesis}\nStrategy: {plan.change_strategy}",
                repair_direction=repair_direction,
                prior_repair_attempts=list(msg.prior_repair_attempts),
            )
        )
    adapter_provider = adapter.context_provider_for_proposer(iteration_ctx, msg)
    if adapter_provider is not None:
        extras.append(adapter_provider)
    provider_text = await _resolve_provider_text(extras)

    from clo.workflow.role_specs import PROPOSER_SPEC

    outcome = await drive_role(
        PROPOSER_SPEC,
        msg,
        iteration_ctx,
        extra_provider_text=provider_text,
    )

    if isinstance(outcome, AbandonSignal):
        # Schema burnout (RoleMalformedPayload) and Check burnout
        # (ProposerCheckBurnoutPayload) both flow through the same edge
        # straight to the run loop as a workflow terminal (ADR-0010).
        await ctx.yield_output(replace(outcome, plan=plan))
        return

    raw_proposer_output = ProposerOutput(proposer_result=outcome)
    processed = adapter.post_process(role, iteration_ctx, raw_proposer_output)
    await ctx.send_message(cast(ProposerOutput, processed))


def _mechanical_precheck(iteration_ctx: IterationContext) -> list[str]:
    """Run the mechanical pre-check: surface compliance + syntax + adapter diff hook.

    Returns a list of error messages; empty list means the pre-check
    passed. The pre-check has no LLM dependency and fails in
    milliseconds. Order matches the cost gradient — cheapest first:

      1. surface-path compliance (optimus-owned)
      2. file syntax (optimus-owned)
      3. ``adapter.proposer_precheck`` (adapter-owned, e.g. freeze-list rules)

    The proposer spec's Check stage reaches this by attribute through
    ``clo.workflow.executors._mechanical_precheck`` so tests can patch
    the diff helpers (``get_diff_stat`` / ``get_diff_text``) on this
    module to short-circuit the real git calls.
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
    Burnout is yielded by the proposer as ``AbandonSignal`` directly to the
    run loop — it never reaches the runner.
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
    # Thread the plan onto the edge so success_evaluator (and the run-loop
    # terminal dispatch, ADR-0010) doesn't need state-bag access.
    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")
    await ctx.send_message(
        EvalOutput(
            evaluation_result=eval_result,
            proposer_result=msg.proposer_result,
            plan=plan,
        )
    )


@executor(id="success_evaluator")
async def success_evaluator_executor(
    msg: EvalOutput, ctx: WorkflowContext[None, SuccessEvalOutput | AbandonSignal]
) -> None:
    """Yield the success-path terminal (ADR-0010).

    Drives :data:`SUCCESS_EVAL_SPEC` through the shared role loop; the
    parsed :class:`SuccessAnalysis` is wrapped into a
    :class:`SuccessEvalOutput` and yielded directly to the run loop as
    the workflow's success terminal.

    Schema burnout abandons the iteration: the metric measurement
    survives in ``RunnerOutput`` / ``EvaluationResult`` on disk, but the
    chain could not produce an interpretation, so the iteration is
    yielded as :class:`AbandonSignal` instead of being promoted to a
    parent-eligible commit.
    """
    iteration_ctx = get_iteration_context(ctx)
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)

    from clo.workflow.role_specs import SUCCESS_EVAL_SPEC

    extra_provider_text = await _resolve_adapter_provider_text(
        adapter, "success_evaluator", iteration_ctx, msg
    )
    outcome = await drive_role(
        SUCCESS_EVAL_SPEC,
        msg,
        iteration_ctx,
        extra_provider_text=extra_provider_text,
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.yield_output(replace(outcome, plan=msg.plan))
        return

    emit = SUCCESS_EVAL_SPEC.output_builder(outcome, msg, iteration_ctx)
    processed = adapter.post_process("success_evaluator", iteration_ctx, emit)
    await ctx.yield_output(cast(SuccessEvalOutput, processed))


@executor(id="failure_evaluator")
async def failure_evaluator_executor(
    msg: RouterOutput,
    ctx: WorkflowContext[RepairRequest, FailureEvalOutput | AbandonSignal],
) -> None:
    """Divergent executor: drive FAILURE_EVAL_SPEC, then dispatch repair/revise.

    The spec produces a :class:`FailureAnalysis`; this executor owns the
    workflow-state-aware routing decision:

    * ``repair_target == "repair"`` and ``repair_attempts < cap`` →
      loop back to the proposer via a typed :class:`RepairRequest`
      (ADR-0001 edges-carry-data — repair history rides on the edge).
    * ``repair_target == "repair"`` and the cap is exhausted →
      :class:`AbandonSignal` with :class:`RepairBurnoutPayload`, yielded
      to the run loop as a workflow terminal (ADR-0010). This is
      workflow-external burnout (the repair counter is workflow state,
      not Role state) so the envelope is constructed inline rather than
      on the spec — see CONTEXT.md §"Role-internal vs workflow-external
      burnout" / PRD #19.
    * ``repair_target == "revise"`` → :class:`FailureEvalOutput` yielded
      to the run loop as a workflow terminal.

    Schema burnout on the underlying Role (handled by ``drive_role`` per
    :data:`FAILURE_EVAL_SPEC`'s ``schema_burnout="abandon"``) emerges as
    an :class:`AbandonSignal` carrying a :class:`RoleMalformedPayload`
    that we yield over the same terminal channel.
    """
    iteration_ctx = get_iteration_context(ctx)
    role: AgentRole = "failure_evaluator"

    repair_attempts: int = ctx.get_state(_REPAIR_ATTEMPTS_KEY) or 0
    repair_history: list[str] = ctx.get_state(_FAILURE_EVAL_REPAIR_HISTORY_KEY) or []
    repair_cap: int = iteration_ctx.policy.stop_conditions.repair_attempts_cap
    adapter = cast(PlatformAdapter, iteration_ctx.adapter)

    plan = ctx.get_state(_PLAN_STATE_KEY) or ExperimentPlan(hypothesis="unknown")

    adapter_provider = adapter.context_provider_for_failure_evaluator(iteration_ctx, msg)
    provider_text = await _resolve_provider_text(
        [adapter_provider] if adapter_provider is not None else []
    )

    from clo.workflow.role_specs import FAILURE_EVAL_SPEC, FailureEvalInput

    payload = FailureEvalInput(router_output=msg, plan=plan, repair_history=repair_history)
    outcome = await drive_role(
        FAILURE_EVAL_SPEC,
        payload,
        iteration_ctx,
        extra_provider_text=provider_text,
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.yield_output(replace(outcome, plan=plan))
        return

    raw_output = FailureEvalOutput(
        failure_analysis=outcome,
        proposer_result=msg.proposer_result,
        runner_output=msg.runner_output,
        plan=plan,
    )
    processed = adapter.post_process(role, iteration_ctx, raw_output)
    failure_eval = cast(FailureEvalOutput, processed)

    if failure_eval.failure_analysis.repair_target == "repair" and repair_attempts >= repair_cap:
        # Repair-burnout: workflow-external (the cap is workflow state,
        # not Role state). Construct the envelope inline rather than on
        # the spec.
        await ctx.yield_output(
            AbandonSignal(
                envelope=RepairBurnoutPayload(
                    final_failure=failure_eval.failure_analysis,
                    repair_attempts=repair_attempts,
                ),
                plan=plan,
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

        await ctx.send_message(
            RepairRequest(
                experiment_plan=plan,
                failure_analysis=failure_eval.failure_analysis,
                prior_repair_attempts=prior_repair_attempts,
            )
        )
        return

    # Revise path: yield FailureEvalOutput to the run loop as the failure terminal.
    await ctx.yield_output(failure_eval)
