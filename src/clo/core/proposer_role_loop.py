"""Role-with-Check state machine for the proposer Role (PRD #16 Slice 4).

Encapsulates the bounded-retry loop:

    1. Run the proposer agent — it edits the worktree.
    2. Run the framework-floor mechanical pre-check (surface + syntax).
       This + ``adapter.proposer_precheck`` together produce the mechanical
       feedback string when they disagree with the diff.
    3. Run ``adapter.proposer_check`` — umbrella deep-concerns hook.
    4. If any step returned non-empty feedback: append it to the proposer's
       Feedback for the next attempt and increment the single in-loop counter.
    5. If the counter exceeds ``policy.stop_conditions.proposer_check_retry_cap``:
       emit a ``ProposerCheckBurnout`` outcome carrying the final feedback.
    6. If steps 2 + 3 both clear: emit ``ProposerCheckPassed`` with the
       :class:`ProposerResult` so the caller can hand off to the runner.

The module is a deep, pure state machine: agent invocation and Check
mechanics are passed in as callables. Tests construct stubs and exercise
the loop without LLM / git / filesystem dependencies. No imports from
``clo.agents`` or ``clo.skills`` — those are layered above ``core``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from clo.models.agents import ExperimentPlan, ProposerResult


@dataclass(frozen=True)
class ProposerCheckPassed:
    """Check stage passed — the patch is on disk, ready for the runner."""

    proposer_result: ProposerResult
    attempts_used: int


@dataclass(frozen=True)
class ProposerCheckBurnout:
    """Check stage failed every attempt up to the configured cap.

    ``final_feedback`` is the Feedback that would have been delivered on
    the (skipped) next attempt — the caller surfaces it as the
    ``proposer_check_burnout`` diagnosis on the abandon envelope.
    """

    final_feedback: str
    attempts_used: int
    proposer_result: ProposerResult | None = None


ProposerLoopOutcome = ProposerCheckPassed | ProposerCheckBurnout


@dataclass(frozen=True)
class ProposerLoopInputs:
    """Adapter-supplied callables that drive the state machine.

    The loop owns control flow; everything that touches I/O — agent calls,
    diff reads, adapter hooks — is passed in. This keeps the module pure
    and lets tests exercise every branch without LLM / git mocks.

    Each callable is invoked with the most recent ``feedback`` (``""`` on
    the first attempt). ``run_proposer`` is responsible for actually
    writing files in the worktree; the loop only orchestrates.
    """

    run_proposer: Callable[[str], Awaitable[ProposerResult | None]]
    """Run the proposer agent with the current Feedback. ``None`` means
    the agent emitted no parseable output — treated as immediate burnout."""

    run_mechanical_check: Callable[[], list[str]]
    """Framework-floor + adapter mechanical pre-check. Returns a list of
    error messages; empty list means the diff passes the cheap checks."""

    run_adapter_check: Callable[
        [ExperimentPlan, int],
        Awaitable[str | None],
    ]
    """Adapter umbrella ``proposer_check`` (typically wraps the critic LLM).
    Returns ``None`` to let the loop pass; a non-empty string becomes the
    next Feedback."""


def _format_mechanical_feedback(errors: list[str]) -> str:
    return "Mechanical validation failed:\n" + "\n".join(f"- {e}" for e in errors)


async def run_proposer_role_loop(
    inputs: ProposerLoopInputs,
    plan: ExperimentPlan,
    *,
    retry_cap: int,
) -> ProposerLoopOutcome:
    """Drive the proposer Role's bounded-retry Check loop.

    ``retry_cap`` is the policy's ``proposer_check_retry_cap`` — the
    maximum number of post-first-attempt retries. ``retry_cap=2`` means
    the proposer runs at most three times before burnout.
    """
    feedback = ""
    attempts = 0
    last_proposer_result: ProposerResult | None = None
    last_feedback = ""

    while True:
        proposer_result = await inputs.run_proposer(feedback)
        attempts += 1

        if proposer_result is None:
            return ProposerCheckBurnout(
                final_feedback="Proposer agent produced no parseable output.",
                attempts_used=attempts,
                proposer_result=None,
            )

        last_proposer_result = proposer_result

        mech_errors = inputs.run_mechanical_check()
        if mech_errors:
            last_feedback = _format_mechanical_feedback(mech_errors)
            if attempts > retry_cap:
                return ProposerCheckBurnout(
                    final_feedback=last_feedback,
                    attempts_used=attempts,
                    proposer_result=last_proposer_result,
                )
            feedback = last_feedback
            continue

        adapter_feedback = await inputs.run_adapter_check(plan, attempts - 1)
        if adapter_feedback is not None:
            last_feedback = adapter_feedback
            if attempts > retry_cap:
                return ProposerCheckBurnout(
                    final_feedback=last_feedback,
                    attempts_used=attempts,
                    proposer_result=last_proposer_result,
                )
            feedback = last_feedback
            continue

        return ProposerCheckPassed(
            proposer_result=proposer_result,
            attempts_used=attempts,
        )
