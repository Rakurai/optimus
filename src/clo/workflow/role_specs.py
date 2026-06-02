"""Concrete :class:`RoleSpec` instances for each LLM-mediated workflow Role.

A :class:`~clo.models.role_spec.RoleSpec` is the single declarative
description of a Role's identity. This module hosts :data:`PLANNER_SPEC`
and :data:`SUCCESS_EVAL_SPEC` today; later slices fill in
``PROPOSER_SPEC`` and ``FAILURE_EVAL_SPEC`` here so a future reader of
any one constant sees the Role's full contract without cross-referencing
executor bodies.

The specs live in ``workflow/`` because their callable fields close over
``agents/``, ``skills/``, and ``adapters/`` types (instructions builders,
skill specs, adapter context providers). The driver
:func:`~clo.core.role_spec.drive_role` consumes them through opaque
``Callable`` fields without crossing the layer boundary.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from clo.adapters.base import AgentRole, PlatformAdapter
from clo.agents.factory import load_role_instructions
from clo.agents.prompts import (
    build_experiment_planner_prompt,
    build_success_evaluator_prompt,
)
from clo.core.git_ops import experiment_branch_name
from clo.models.agents import ExperimentPlan, SuccessAnalysis
from clo.models.role_spec import RoleSpec
from clo.skills.history_explorer import build_history_explorer_specs
from clo.skills.memory_reader import build_memory_reader_specs

if TYPE_CHECKING:
    from clo.messages import IterationContext
    from clo.role_runner import SkillSpec

__all__ = ["PLANNER_SPEC", "SUCCESS_EVAL_SPEC"]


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


def _build_planner_skills(ctx: IterationContext) -> list[SkillSpec]:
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
    skills_builder=_build_planner_skills,
    prompt_builder=_build_planner_prompt,
    output_builder=_build_planner_output,
    response_format=ExperimentPlan,
    trigger="Propose the next experiment.",
    malformed_reason="planner_malformed",
    schema_burnout="halt",
    checks=(),
    check_burnout_envelope=None,
    feedback_formatter=None,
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
# Success evaluator (Enrichment Role).
# ----------------------------------------------------------------------


def _build_success_eval_skills(ctx: IterationContext) -> list[SkillSpec]:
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
    skills_builder=_build_success_eval_skills,
    prompt_builder=_build_success_eval_prompt,
    output_builder=_build_success_eval_output,
    response_format=SuccessAnalysis,
    trigger="Evaluate this successful run.",
    malformed_reason="success_evaluator_malformed",
    schema_burnout="abandon",
    checks=(),
    check_burnout_envelope=None,
    feedback_formatter=None,
)
"""Success evaluator Role (Enrichment).

Schema burnout abandons the iteration. The metric measurement survives in
``RunnerOutput`` and ``EvaluationResult`` on disk under ``output_dir``;
the abandon marker commit carries a structured trailer pointing at those
artifacts. The measurement is not promoted to a parent-eligible commit
because the chain could not articulate an interpretation — ``success``
outcome means both measurement *and* interpretation are present.
"""
