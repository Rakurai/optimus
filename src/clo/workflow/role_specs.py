"""Concrete :class:`RoleSpec` instances for each LLM-mediated workflow Role.

A :class:`~clo.models.role_spec.RoleSpec` is the single declarative
description of a Role's identity. This module hosts one constant per
Role — :data:`PLANNER_SPEC`, :data:`PROPOSER_SPEC`,
:data:`SUCCESS_EVAL_SPEC`, :data:`FAILURE_EVAL_SPEC` — so a future reader
of any one constant sees the Role's full contract without
cross-referencing executor bodies.

The specs live in ``workflow/`` because their callable fields close over
``agents/``, ``skills/``, and ``adapters/`` types (instructions builders,
skill specs, adapter context providers). The driver
:func:`~clo.core.role_spec.drive_role` consumes them through opaque
``Callable`` fields without crossing the layer boundary.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from clo.adapters.base import AgentRole, PlatformAdapter
from clo.agents.factory import load_role_instructions
from clo.agents.prompts import (
    build_experiment_planner_prompt,
    build_failure_evaluator_prompt,
    build_patch_proposer_prompt,
    build_success_evaluator_prompt,
    format_proposer_feedback,
)
from clo.core.abandon_envelope import ProposerCheckBurnoutPayload
from clo.core.git_ops import experiment_branch_name, get_diff_stat, get_diff_text
from clo.core.proposer_precheck import check_surface_compliance, check_syntax
from clo.core.role_loop import RoleCheckBurnout
from clo.llm import TransientCallError
from clo.models.agents import (
    ExperimentPlan,
    FailureAnalysis,
    ProposerResult,
    SuccessAnalysis,
)
from clo.models.role_spec import RoleSpec
from clo.skills.history_explorer import build_history_explorer_specs
from clo.skills.memory_reader import build_memory_reader_specs
from clo.skills.patch_validator import build_patch_validator_specs
from clo.skills.patch_writer import build_patch_writer_specs
from clo.skills.surface_reader import build_surface_reader_specs

if TYPE_CHECKING:
    from clo.messages import IterationContext, RouterOutput
    from clo.role_runner import SkillSpec

__all__ = [
    "FAILURE_EVAL_SPEC",
    "PLANNER_SPEC",
    "PROPOSER_SPEC",
    "SUCCESS_EVAL_SPEC",
    "FailureEvalInput",
    "mechanical_precheck",
]


@dataclass(frozen=True)
class FailureEvalInput:
    """Carrier for the failure-evaluator's ``drive_role`` invocation.

    The Role's prompt needs three pieces — the router output, the plan,
    and the repair history — but only the router output crosses the
    workflow edge into ``failure_evaluator_executor``. The executor
    rehydrates the plan and history from its workflow-state slots, packs
    them into this dataclass, and hands the result to ``drive_role`` as
    ``msg``. Keeps :data:`FAILURE_EVAL_SPEC`'s ``prompt_builder`` a pure
    function of ``(role, msg, ctx)`` instead of having it reach into
    :class:`WorkflowContext` state — Role specs don't see workflow state
    (CONTEXT.md §"Runner context").
    """

    router_output: RouterOutput
    plan: ExperimentPlan
    repair_history: list[str] = field(default_factory=list)


def _build_instructions(role: AgentRole, ctx: IterationContext) -> str:
    """Compose the Role's base prompt with the adapter's per-Role addendum.

    Pre-merging the two strings here keeps the runner seam string-typed
    (ADR-0006) — the runner sees one ``instructions`` argument, never an
    adapter handle.
    """
    base = load_role_instructions(role)
    adapter = cast(PlatformAdapter, ctx.adapter)
    addendum = adapter.prompt_fragment(role)
    return f"{base}\n\n{addendum}" if addendum else base


def _build_analysis_skills(ctx: IterationContext) -> list[SkillSpec]:
    """Skill set shared by the planner, success_evaluator, and failure_evaluator."""
    branch = experiment_branch_name(ctx.run_id)
    specs: list[SkillSpec] = []
    specs.extend(
        build_history_explorer_specs(
            branch=branch,
            repo_path=ctx.repo_path,
            policy=ctx.policy,
        )
    )
    specs.extend(build_memory_reader_specs(repo_path=ctx.repo_path))
    return specs


# ----------------------------------------------------------------------
# Experiment planner (Routing Role, halts on schema burnout — ADR-0009).
# ----------------------------------------------------------------------


def _build_planner_prompt(
    role: AgentRole,  # noqa: ARG001 — uniform RoleSpec.prompt_builder signature
    msg: object,  # noqa: ARG001 — planner takes IterationInput; only ctx is used
    ctx: IterationContext,
) -> str:
    return build_experiment_planner_prompt(ctx)


def _build_planner_output(
    plan: ExperimentPlan,
    msg: object,  # noqa: ARG001 — uniform RoleSpec.output_builder signature
    ctx: IterationContext,  # noqa: ARG001 — uniform RoleSpec.output_builder signature
) -> object:
    """Wrap the planner's parsed value into the ``PlanResult`` workflow message.

    Imported lazily so this module stays free of inter-executor message
    imports at module load — :class:`PlanResult` lives in :mod:`clo.messages`,
    which would otherwise create a cycle through the workflow imports.
    """
    from clo.messages import PlanResult

    return PlanResult(
        experiment_plan=plan,
        stop_recommendation=plan.stop_recommendation,
        stop_reason=plan.stop_reason or "",
    )


PLANNER_SPEC = RoleSpec(
    role="experiment_planner",
    instructions_builder=_build_instructions,
    skills_builder=_build_analysis_skills,
    prompt_builder=_build_planner_prompt,
    output_builder=_build_planner_output,
    response_format=ExperimentPlan,
    trigger="Propose the next experiment.",
    malformed_reason="planner_malformed",
    schema_burnout="halt",
)
"""Experiment planner Role.

Schema burnout halts the chain (ADR-0009). The planner has no upstream
correction signal — its input is the experiment history, which doesn't
change between retries within a single iteration — so retrying with
near-identical context only burns LLM budget. Operators see exit code 2
and a typed :class:`~clo.core.role_spec.RoleHalt` payload on
:attr:`~clo.core.run_loop.RunResult.halt`.
"""


# ----------------------------------------------------------------------
# Patch proposer (Routing Role, two Check stages, abandon on schema burnout).
# ----------------------------------------------------------------------


def _build_proposer_skills(ctx: IterationContext) -> list[SkillSpec]:
    specs: list[SkillSpec] = []
    specs.extend(
        build_surface_reader_specs(
            worktree_path=ctx.worktree_path,
            manifest=ctx.manifest,
        )
    )
    specs.extend(
        build_patch_writer_specs(
            worktree_path=ctx.worktree_path,
            manifest=ctx.manifest,
        )
    )
    specs.extend(
        build_patch_validator_specs(
            worktree_path=ctx.worktree_path,
            manifest=ctx.manifest,
            baseline_ref=ctx.baseline_ref,
        )
    )
    return specs


def _build_proposer_prompt(
    role: AgentRole,  # noqa: ARG001 — uniform RoleSpec.prompt_builder signature
    msg: object,
    ctx: IterationContext,  # noqa: ARG001 — proposer prompt depends only on the plan on the edge
) -> str:
    from clo.messages import PlanResult, RepairRequest

    if isinstance(msg, (PlanResult, RepairRequest)):
        return build_patch_proposer_prompt(msg.experiment_plan)
    raise TypeError(f"patch_proposer received unexpected message type: {type(msg).__name__}")


def mechanical_precheck(ctx: IterationContext) -> list[str]:
    """Run the mechanical pre-check: surface compliance + syntax + adapter diff hook.

    Returns a list of error messages; empty list means the pre-check
    passed. The pre-check has no LLM dependency and fails in
    milliseconds. Order matches the cost gradient — cheapest first:

      1. surface-path compliance (optimus-owned)
      2. file syntax (optimus-owned)
      3. ``adapter.proposer_precheck`` (adapter-owned, e.g. freeze-list rules)

    Public so the proposer test suite (and any future direct caller) can
    exercise the same pre-check the proposer Role's Check stage runs.
    """
    errors: list[str] = []
    worktree = ctx.worktree_path

    try:
        changed_files = get_diff_stat(cwd=worktree, baseline=ctx.baseline_ref)
    except Exception as e:
        return [f"diff failed: {e}"]

    surface_errs = check_surface_compliance(changed_files, ctx.manifest.surface)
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

    adapter = cast(PlatformAdapter, ctx.adapter)
    try:
        diff_text = get_diff_text(cwd=worktree, baseline=ctx.baseline_ref)
    except Exception as e:
        return [f"diff read failed: {e}"]

    adapter_objections = adapter.proposer_precheck(diff_text, ctx)
    errors.extend(f"adapter.proposer_precheck: {o.message}" for o in adapter_objections)

    return errors


def _proposer_checks_builder(
    msg: object,
    ctx: IterationContext,
) -> tuple[Callable[[ProposerResult, int], Awaitable[str | None]], ...]:
    """Build the proposer's two Check stages, closed over the iteration's plan.

    The stages compose: mechanical pre-check (surface + syntax + adapter
    objections) first, then the adapter's umbrella ``proposer_check``
    hook (typically wraps an adversarial critic LLM). The first
    non-``None`` Feedback wins per :func:`run_role_loop`'s contract.
    """
    from clo.messages import PlanResult, RepairRequest

    if not isinstance(msg, (PlanResult, RepairRequest)):
        raise TypeError(f"patch_proposer received unexpected message type: {type(msg).__name__}")
    plan = msg.experiment_plan
    adapter = cast(PlatformAdapter, ctx.adapter)

    async def _mechanical_stage(
        _result: ProposerResult,
        _prior: int,
    ) -> str | None:
        # Indirected through the executors module attribute so tests
        # patching ``clo.workflow.executors._mechanical_precheck`` (the
        # established pin-point per ADR-0003 / PRD #17 Slice 3 tests)
        # continue to work after the divergent-executor refactor.
        from clo.workflow import executors as _executors

        errors = _executors._mechanical_precheck(ctx)
        if not errors:
            return None
        return "Mechanical validation failed:\n" + "\n".join(f"- {e}" for e in errors)

    async def _adapter_stage(
        _result: ProposerResult,
        prior_failed: int,
    ) -> str | None:
        # Indirect through the executors module attribute so existing
        # tests (``test_repair_loopback_message_edge``,
        # ``TestProposerCriticTransientExemption``) that monkey-patch
        # ``clo.workflow.executors.get_diff_text`` still take effect.
        import clo.workflow.executors as _executors

        try:
            diff_text = _executors.get_diff_text(  # type: ignore[attr-defined]
                cwd=ctx.worktree_path,
                baseline=ctx.baseline_ref,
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
            return adapter.proposer_check(diff_text, ctx, plan, prior_failed)
        except TransientCallError as e:
            return (
                f"The proposer-critic could not complete due to a transient LLM failure ({e}). "
                "Consider whether the change is unusually large or whether to simplify before "
                "re-running."
            )

    return (_mechanical_stage, _adapter_stage)


def _proposer_check_burnout_envelope(
    burnout: RoleCheckBurnout[ProposerResult],
    ctx: IterationContext,  # noqa: ARG001 — burnout envelope is plan-independent
) -> ProposerCheckBurnoutPayload:
    """Map proposer Check burnout to its abandon-envelope payload.

    Mechanical or critic Feedback never cleared across the retry budget.
    The patch is on disk but the Check rejected it; surface as the
    operator-facing model-quality bucket carrying the final feedback prose.
    """
    return ProposerCheckBurnoutPayload(
        llm_prose=burnout.final_feedback,
        proposer_attempts=burnout.attempts_used,
    )


PROPOSER_SPEC = RoleSpec(
    role="patch_proposer",
    instructions_builder=_build_instructions,
    skills_builder=_build_proposer_skills,
    prompt_builder=_build_proposer_prompt,
    response_format=ProposerResult,
    trigger="Implement the experiment plan.",
    malformed_reason="proposer_malformed",
    schema_burnout="abandon",
    checks_builder=_proposer_checks_builder,
    check_burnout_envelope=_proposer_check_burnout_envelope,
    feedback_formatter=format_proposer_feedback,
)
"""Patch proposer Role (Routing).

Two Check stages — the framework-floor mechanical pre-check and the
adapter's umbrella ``proposer_check`` hook — share one
``proposer_check_retry_cap`` budget. Schema burnout abandons the
iteration with a :class:`RoleMalformedPayload` envelope; Check burnout
abandons with a :class:`ProposerCheckBurnoutPayload`. Both abandon
shapes flow as :class:`AbandonSignal` over the
``patch_proposer → memory_summarizer`` edge — never up to the run loop
as a chain-halting exception (ADR-0009 reserves that for Roles with no
upstream correction signal).
"""


# ----------------------------------------------------------------------
# Success evaluator (Enrichment Role).
# ----------------------------------------------------------------------


def _build_success_eval_prompt(
    role: AgentRole,  # noqa: ARG001 — uniform RoleSpec.prompt_builder signature
    msg: object,
    ctx: IterationContext,
) -> str:
    from clo.messages import EvalOutput as _EvalOutput

    eval_msg = cast("_EvalOutput", msg)
    return build_success_evaluator_prompt(eval_msg, ctx, eval_msg.plan)


def _build_success_eval_output(
    analysis: SuccessAnalysis,
    msg: object,
    ctx: IterationContext,  # noqa: ARG001 — uniform RoleSpec.output_builder signature
) -> object:
    """Wrap the parsed :class:`SuccessAnalysis` into a ``SuccessEvalOutput`` edge.

    Imported lazily to keep this module out of ``clo.messages``'s import
    cycle (the messages module pulls in workflow types transitively at
    load time).
    """
    from clo.messages import EvalOutput as _EvalOutput
    from clo.messages import SuccessEvalOutput as _SuccessEvalOutput

    eval_msg = cast("_EvalOutput", msg)
    return _SuccessEvalOutput(
        success_analysis=analysis,
        proposer_result=eval_msg.proposer_result,
        evaluation_result=eval_msg.evaluation_result,
        plan=eval_msg.plan,
    )


SUCCESS_EVAL_SPEC = RoleSpec(
    role="success_evaluator",
    instructions_builder=_build_instructions,
    skills_builder=_build_analysis_skills,
    prompt_builder=_build_success_eval_prompt,
    output_builder=_build_success_eval_output,
    response_format=SuccessAnalysis,
    trigger="Evaluate this successful run.",
    malformed_reason="success_evaluator_malformed",
    schema_burnout="abandon",
)
"""Success evaluator Role (Enrichment).

Schema burnout abandons the iteration. The metric measurement survives in
``RunnerOutput`` and ``EvaluationResult`` on disk under ``output_dir``;
the abandon marker commit carries a structured trailer pointing at those
artifacts. The measurement is not promoted to a parent-eligible commit
because the chain could not articulate an interpretation — ``success``
outcome means both measurement *and* interpretation are present.
"""


# ----------------------------------------------------------------------
# Failure evaluator (Routing Role, abandon on schema burnout).
# ----------------------------------------------------------------------


def _build_failure_eval_prompt(
    role: AgentRole,  # noqa: ARG001 — uniform RoleSpec.prompt_builder signature
    msg: object,
    ctx: IterationContext,
) -> str:
    payload = cast("FailureEvalInput", msg)
    return build_failure_evaluator_prompt(
        payload.router_output, ctx, payload.repair_history, payload.plan
    )


FAILURE_EVAL_SPEC = RoleSpec(
    role="failure_evaluator",
    instructions_builder=_build_instructions,
    skills_builder=_build_analysis_skills,
    prompt_builder=_build_failure_eval_prompt,
    response_format=FailureAnalysis,
    trigger="Diagnose this failure.",
    malformed_reason="failure_evaluator_malformed",
    schema_burnout="abandon",
)
"""Failure evaluator Role (Routing).

Schema burnout abandons the iteration with a
:class:`RoleMalformedPayload`. Repair-burnout (the workflow-external
``repair_attempts_cap``) is constructed inline in the executor body —
that is workflow-state burnout, not Role-loop burnout, so it doesn't
belong on the spec (CONTEXT.md §"Role-internal vs workflow-external
burnout"; PRD #19).

Routing between ``repair`` and ``revise`` outcomes also lives in the
executor: the spec produces a :class:`FailureAnalysis`, and the executor
dispatches on ``repair_target`` to emit either a :class:`RepairRequest`
loopback or a :class:`FailureEvalOutput` terminal.
"""
