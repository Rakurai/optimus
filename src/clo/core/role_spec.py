"""Uniform driver for :class:`~clo.models.role_spec.RoleSpec` execution.

Every LLM-mediated workflow Role flows through :func:`drive_role`. The
driver owns the mechanical wiring that used to be repeated per executor:
resolve the per-Role runner, build the skill set and dynamic prompt,
register the Role's Check stages, run the shared role loop, then map the
outcome to one of three uniform shapes:

* ``T`` — the parsed (and ``post_process``-ed) value on success.
* :class:`~clo.messages.AbandonSignal` — a workflow-internal burnout that
  routes the iteration to the run loop's abandon path.
* :class:`RoleHalt` raised — a chain-halting burnout (planner schema
  burnout today; future Roles with ``schema_burnout="halt"`` join in).

Schema-burnout policy is declarative on the spec (``"halt"`` /
``"abandon"``); Check-burnout policy is implicit
(spec-supplied ``check_burnout_envelope`` callback). Workflow-external
budgets (e.g. ``repair_attempts_cap``) stay in the executor body — the
spec models the Role, not the workflow it runs in.

The driver lives in ``core/`` because it composes ``role_loop``, the
abandon-envelope models, and the runner seam without needing
``agents/`` / ``skills/`` / ``workflow/`` imports — the spec's callable
fields are opaque to the driver, and the workflow layer fills them in
with whatever skill / prompt builders it likes.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel

from clo.core.abandon_envelope import AbandonedEnvelope, RoleMalformedPayload
from clo.core.role_loop import (
    RoleCheckBurnout,
    RolePassed,
    RoleSchemaBurnout,
    run_role_loop,
)
from clo.messages import AbandonSignal
from clo.models.role_spec import RoleSpec
from clo.role_runner import RoleRunner, SkillSpec, reconcile_skills

if TYPE_CHECKING:
    from clo.messages import IterationContext

__all__ = ["RoleHalt", "drive_role"]


class RoleHalt(Exception):  # noqa: N818 — paired payload model uses the same name
    """A Role's schema burnout is configured as halt-the-chain (ADR-0009).

    Symmetric with :class:`clo.llm.TransientCallError`'s halt behavior —
    both signal "the chain cannot continue and retrying won't help."

    The run loop catches :class:`RoleHalt` alongside
    :class:`~clo.llm.TransientCallError` and surfaces a typed
    :class:`~clo.core.run_loop.RoleHalt` payload on
    :attr:`~clo.core.run_loop.RunResult.halt`, so the CLI seam can
    dispatch on the discriminated union without string-matching
    ``stop_reason``.

    A halt does **not** consume a ``max_abandoned_iterations`` slot; that
    budget is reserved for recoverable model-output quality failures
    (proposer / evaluator burnout where a fresh iteration may succeed).
    """

    def __init__(self, role: str, envelope: AbandonedEnvelope) -> None:
        super().__init__(f"Role {role!r} halted: {envelope.reason}")
        self.role = role
        self.envelope = envelope


async def drive_role[T: BaseModel](
    spec: RoleSpec,
    msg: object,
    iteration_ctx: IterationContext,
    *,
    extra_provider_text: str = "",
    retry_cap: int | None = None,
) -> T | AbandonSignal:
    """Drive ``spec`` through one bounded retry-with-Feedback loop.

    Resolves the runner via ``adapter.role_runner(spec.role)``, builds
    the dynamic prompt and skill set from the spec's callables,
    registers the spec's Check stages with :func:`run_role_loop`, then
    maps the three terminal shapes to the uniform ``T | AbandonSignal``
    contract — except for ``schema_burnout == "halt"``, which raises
    :class:`RoleHalt` rather than returning.

    ``retry_cap`` defaults to ``policy.stop_conditions.schema_retry_cap``
    for schema-only Roles and ``proposer_check_retry_cap`` for Roles
    with Check stages registered. Callers needing a different bound pass
    it explicitly.

    ``extra_provider_text`` is pre-resolved adapter ``ContextProvider``
    text the executor stitched together — kept on the executor side so
    ``drive_role`` doesn't import ``agent_framework`` types.
    """
    adapter = iteration_ctx.adapter
    runner: RoleRunner = adapter.role_runner(spec.role)  # type: ignore[attr-defined]

    skills_raw: Sequence[SkillSpec] = spec.skills_builder(iteration_ctx)
    reconciled = reconcile_skills(list(skills_raw), runner, role=spec.role)

    instructions: str = spec.instructions_builder(spec.role, iteration_ctx)
    base_prompt: str = spec.prompt_builder(spec.role, msg, iteration_ctx)

    parts = [base_prompt, extra_provider_text, spec.trigger]
    composed = "\n\n".join(p for p in parts if p)

    async def run_agent(feedback: str) -> T:
        prompt = composed
        if feedback:
            text = spec.feedback_formatter(feedback) if spec.feedback_formatter else feedback
            prompt = f"{prompt}\n\n{text}"
        return await runner.run_role(
            instructions=instructions,
            dynamic_prompt=prompt,
            skills=reconciled,
            response_format=cast(type[T], spec.response_format),
            ctx=iteration_ctx,
        )

    # Spec.checks is the static base set; spec.checks_builder lets a Role
    # close its Check stages over per-iteration state (proposer plan,
    # repair attempt count, etc.). The two compose: static checks run
    # first, then the dynamic ones.
    dynamic_checks: tuple[Callable[..., Any], ...] = ()
    if spec.checks_builder is not None:
        dynamic_checks = tuple(spec.checks_builder(msg, iteration_ctx))
    all_checks = (*spec.checks, *dynamic_checks)

    if retry_cap is None:
        sc = iteration_ctx.policy.stop_conditions
        retry_cap = sc.proposer_check_retry_cap if all_checks else sc.schema_retry_cap

    checks_typed: Sequence[Callable[[T, int], Awaitable[str | None]]] = cast(
        "Sequence[Callable[[T, int], Awaitable[str | None]]]",
        all_checks,
    )

    outcome = await run_role_loop(
        run_agent=run_agent,
        checks=checks_typed,
        schema_name=spec.response_format.__name__,
        retry_cap=retry_cap,
    )

    if isinstance(outcome, RoleSchemaBurnout):
        if spec.schema_burnout == "halt":
            raise RoleHalt(
                spec.role,
                RoleMalformedPayload(
                    reason=spec.malformed_reason,
                    last_raw_output=outcome.last_raw_output,
                    retry_count=iteration_ctx.policy.stop_conditions.schema_retry_cap,
                ),
            )
        # "abandon"
        return AbandonSignal(
            envelope=RoleMalformedPayload(
                reason=spec.malformed_reason,
                last_raw_output=outcome.last_raw_output,
                retry_count=iteration_ctx.policy.stop_conditions.schema_retry_cap,
            )
        )

    if isinstance(outcome, RoleCheckBurnout):
        assert spec.check_burnout_envelope is not None  # validator guarantees
        envelope = spec.check_burnout_envelope(outcome, iteration_ctx)
        return AbandonSignal(envelope=envelope)

    assert isinstance(outcome, RolePassed)
    return outcome.result
