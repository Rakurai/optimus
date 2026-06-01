"""Proposer-specific wiring over the generic role retry-with-Feedback loop.

The state machine itself lives in :mod:`clo.core.role_loop`. This module
adapts it to the proposer's two check stages — the framework-floor
mechanical pre-check (sync, deterministic) and the adapter's umbrella
critic (``adapter.proposer_check``, typically the critic LLM) — and
formats the mechanical feedback string.

The four other LLM roles (planner, success/failure evaluators, memory
summarizer) call ``run_role_loop`` directly with ``checks=()``; only the
proposer registers stages here.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from clo.core.role_loop import (
    RoleCheckBurnout,
    RoleSchemaBurnout,
    run_role_loop,
)
from clo.models.agents import ExperimentPlan, ProposerResult


@dataclass(frozen=True)
class ProposerCheckPassed:
    """Check stage passed — the patch is on disk, ready for the runner.

    Field names use proposer vocabulary (``proposer_result``) rather than
    the generic ``result`` of :class:`RolePassed` so call sites at the
    executor and in tests read naturally.
    """

    proposer_result: ProposerResult
    attempts_used: int


@dataclass(frozen=True)
class ProposerLoopInputs:
    """Adapter-supplied callables that drive the proposer state machine.

    The loop owns control flow; everything that touches I/O — agent calls,
    diff reads, adapter hooks — is passed in. This keeps the module pure
    and lets tests exercise every branch without LLM / git mocks.
    """

    run_proposer: Callable[[str], Awaitable[ProposerResult]]
    """Run the proposer agent with the current Feedback (``""`` on the first
    attempt). Raising :class:`clo.llm.StructuredOutputError` folds the
    validation error into a Feedback retry; on burnout the loop returns
    :class:`ProposerCheckBurnout(reason="schema_failed")` so the executor
    dispatches :class:`RoleMalformedPayload`.
    """

    run_mechanical_check: Callable[[], list[str]]
    """Framework-floor + adapter mechanical pre-check. Empty list means the
    diff passed the cheap checks."""

    run_adapter_check: Callable[[ExperimentPlan, int], Awaitable[str | None]]
    """Adapter umbrella ``proposer_check`` — typically wraps the critic LLM.
    Returns ``None`` to pass; a non-empty string becomes the next Feedback."""


@dataclass(frozen=True)
class ProposerCheckBurnout:
    """Check stage failed every attempt up to the configured cap.

    ``reason`` discriminates which abandon envelope the executor builds:

    * ``"check_failed"`` → :class:`ProposerCheckBurnoutPayload`. Mechanical
      or critic feedback never cleared.
    * ``"schema_failed"`` → :class:`RoleMalformedPayload`. The agent never
      produced parseable structured output. ``last_raw_output`` is the
      model's text on the final attempt.

    A future cleanup could fold the executor's dispatch into this module
    and drop the discriminator entirely; today it's the smallest delta.
    """

    final_feedback: str
    attempts_used: int
    proposer_result: ProposerResult | None = None
    reason: str = "check_failed"
    last_raw_output: str = ""


ProposerLoopOutcome = ProposerCheckPassed | ProposerCheckBurnout


def _format_mechanical_feedback(errors: list[str]) -> str:
    return "Mechanical validation failed:\n" + "\n".join(f"- {e}" for e in errors)


async def run_proposer_role_loop(
    inputs: ProposerLoopInputs,
    plan: ExperimentPlan,
    *,
    retry_cap: int,
) -> ProposerLoopOutcome:
    """Drive the proposer Role's bounded-retry Check loop.

    ``retry_cap`` is ``policy.stop_conditions.proposer_check_retry_cap`` —
    the max retries beyond the first attempt. The schema-and-check budget
    is shared (PRD #17 Slice 2): one budget covers unparseable agent
    output, mechanical-precheck objections, and critic feedback alike.
    """

    async def mechanical_stage(_result: ProposerResult, _prior: int) -> str | None:
        errors = inputs.run_mechanical_check()
        if not errors:
            return None
        return _format_mechanical_feedback(errors)

    async def adapter_stage(_result: ProposerResult, prior_failed: int) -> str | None:
        return await inputs.run_adapter_check(plan, prior_failed)

    outcome = await run_role_loop(
        run_agent=inputs.run_proposer,
        checks=(mechanical_stage, adapter_stage),
        schema_name=ProposerResult.__name__,
        retry_cap=retry_cap,
    )

    if isinstance(outcome, RoleSchemaBurnout):
        return ProposerCheckBurnout(
            final_feedback=outcome.final_feedback,
            attempts_used=outcome.attempts_used,
            proposer_result=None,
            reason="schema_failed",
            last_raw_output=outcome.last_raw_output,
        )
    if isinstance(outcome, RoleCheckBurnout):
        return ProposerCheckBurnout(
            final_feedback=outcome.final_feedback,
            attempts_used=outcome.attempts_used,
            proposer_result=outcome.last_result,
            reason="check_failed",
        )
    # RolePassed — translate to the proposer-named outcome shape.
    return ProposerCheckPassed(
        proposer_result=outcome.result,
        attempts_used=outcome.attempts_used,
    )
