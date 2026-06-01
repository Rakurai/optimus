"""Role retry-with-Feedback state machine, shared across every LLM role.

Every role's executor follows the same control-flow shape:

    1. Call the role's agent with the current Feedback (empty on first attempt).
    2. If the agent raises :class:`clo.llm.StructuredOutputError`, the
       runner has already exhausted its own bounded schema-retry budget
       (ADR-0006). Surface that immediately as :class:`RoleSchemaBurnout`
       — the framework loop does not re-retry on schema failure.
    3. Otherwise, run the role's check stages in sequence. Each stage returns
       ``None`` (pass) or a Feedback string (block). The first non-``None``
       string becomes the next attempt's Feedback.
    4. The framework retry budget covers Check failures only — cap N allows
       N retries beyond the first attempt. Schema retry is the runner's job.
    5. On burnout, return one of two terminal shapes so the caller can pick
       the right :class:`clo.models.abandon_envelope.AbandonedEnvelope`:

       * :class:`RoleSchemaBurnout` — runner exhausted its schema budget.
         Caller dispatches :class:`RoleMalformedPayload`.
       * :class:`RoleCheckBurnout` — a check stage never cleared. The
         proposer Role uses this; it dispatches
         :class:`ProposerCheckBurnoutPayload`. Schema-only roles never
         see this outcome because they register zero check stages.

The four non-proposer LLM roles (planner, success/failure evaluators,
memory summarizer) register ``checks=[]`` and only ever observe the
schema-burnout terminal. The proposer registers two stages — the
framework-floor mechanical pre-check and the adapter's umbrella critic
(``adapter.proposer_check``).

The module is a deep, pure state machine: agent invocation and check
mechanics are passed in as callables. Tests construct stubs and exercise
every transition without LLM / git / filesystem dependencies. No imports
from ``clo.agents`` or ``clo.skills`` — those layer above ``core``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from clo.llm import StructuredOutputError


@dataclass(frozen=True)
class RolePassed[T]:
    """Agent produced a parseable result and every check stage cleared."""

    result: T
    attempts_used: int


@dataclass(frozen=True)
class RoleSchemaBurnout:
    """Agent never produced parseable structured output across the budget.

    Caller maps this to :class:`RoleMalformedPayload` for the abandon
    envelope. ``last_raw_output`` is the model's text on the final attempt.
    """

    final_feedback: str
    attempts_used: int
    last_raw_output: str


@dataclass(frozen=True)
class RoleCheckBurnout[T]:
    """A check stage never cleared across the retry budget.

    The proposer Role's two check stages (mechanical pre-check + adapter
    critic) burn out into this shape, which the executor maps to
    :class:`ProposerCheckBurnoutPayload`. Schema-only roles never produce
    this outcome because they register zero check stages.

    ``last_result`` is the most recent parseable agent output — the patch
    is on disk in the proposer's case, even though check disagreed.
    """

    final_feedback: str
    attempts_used: int
    last_result: T | None


type RoleLoopOutcome[T] = RolePassed[T] | RoleSchemaBurnout | RoleCheckBurnout[T]


type CheckStage[T] = Callable[[T, int], Awaitable[str | None]]
"""A check stage: ``(agent_result, prior_failed_attempts) -> feedback | None``.

Returns ``None`` to pass; a non-empty string becomes the next Feedback.
``prior_failed_attempts`` lets stateful checks (e.g. an adapter critic that
escalates with repeated failure) react to retry pressure.
"""


async def run_role_loop[T](
    *,
    run_agent: Callable[[str], Awaitable[T]],
    checks: Sequence[CheckStage[T]] = (),
    schema_name: str,
    retry_cap: int,
) -> RoleLoopOutcome[T]:
    """Drive the role's bounded retry-with-Feedback loop.

    ``retry_cap`` is the maximum number of post-first-attempt retries.
    ``retry_cap=2`` allows three total attempts before burnout. The budget
    is shared across schema failures (agent unparseable) and check
    failures (mechanical / critic objections).

    Check stages run in sequence; the first stage to return non-``None``
    short-circuits the rest and triggers a retry. This matches the cost
    gradient — cheap checks first, expensive (LLM-calling) checks last.
    """
    feedback = ""
    attempts = 0
    last_result: T | None = None

    while True:
        try:
            result = await run_agent(feedback)
        except StructuredOutputError as exc:
            # The runner already exhausted its own schema-retry budget
            # (ADR-0006). Surface the burnout immediately — schema retry
            # is the runner's job, Check retry is ours.
            attempts += 1
            return RoleSchemaBurnout(
                final_feedback=exc.to_feedback(schema_name),
                attempts_used=attempts,
                last_raw_output=exc.last_raw_output,
            )
        attempts += 1
        last_result = result

        objection: str | None = None
        for check in checks:
            objection = await check(result, attempts - 1)
            if objection is not None:
                break

        if objection is None:
            return RolePassed(result=result, attempts_used=attempts)

        if attempts > retry_cap:
            return RoleCheckBurnout(
                final_feedback=objection,
                attempts_used=attempts,
                last_result=last_result,
            )
        feedback = objection
