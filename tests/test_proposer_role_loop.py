"""Unit tests for ``core.proposer_role_loop`` — the proposer Role's Check loop.

The loop is a pure state machine: agent runs and Check mechanics are passed
in as callables. Tests exercise every transition (first-attempt success,
mechanical retry, critic retry, mechanical burnout, critic burnout, mixed
retries) without touching git, filesystem, or LLM.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from clo.core.proposer_role_loop import (
    ProposerCheckBurnout,
    ProposerCheckPassed,
    ProposerLoopInputs,
    run_proposer_role_loop,
)
from clo.llm import StructuredOutputError
from clo.models.agents import ExperimentPlan, ProposerResult


@dataclass
class _Stubs:
    """Records what the loop saw and supplies canned answers per attempt.

    A per-attempt entry is either a ``ProposerResult`` (success) or a
    ``BaseException`` (raised by the stub to simulate ``run_proposer``
    raising — typically ``StructuredOutputError`` for the schema-retry path).
    """

    proposer_results: list[ProposerResult | BaseException]
    mechanical_errors_per_attempt: list[list[str]]
    adapter_feedback_per_attempt: list[str | None]

    feedback_seen: list[str] = field(default_factory=list)
    prior_failed_attempts_seen: list[int] = field(default_factory=list)

    def to_inputs(self) -> ProposerLoopInputs:
        attempt_index = {"i": 0}
        mech_index = {"i": 0}
        critic_index = {"i": 0}

        async def run_proposer(feedback: str) -> ProposerResult:
            self.feedback_seen.append(feedback)
            i = attempt_index["i"]
            attempt_index["i"] += 1
            entry = self.proposer_results[i]
            if isinstance(entry, BaseException):
                raise entry
            return entry

        def run_mechanical_check() -> list[str]:
            i = mech_index["i"]
            mech_index["i"] += 1
            return self.mechanical_errors_per_attempt[i]

        async def run_adapter_check(_plan: ExperimentPlan, prior_failed: int) -> str | None:
            self.prior_failed_attempts_seen.append(prior_failed)
            i = critic_index["i"]
            critic_index["i"] += 1
            return self.adapter_feedback_per_attempt[i]

        return ProposerLoopInputs(
            run_proposer=run_proposer,
            run_mechanical_check=run_mechanical_check,
            run_adapter_check=run_adapter_check,
        )


_PLAN = ExperimentPlan(hypothesis="h")


def _run(stubs: _Stubs, *, retry_cap: int = 2) -> object:
    return asyncio.run(run_proposer_role_loop(stubs.to_inputs(), _PLAN, retry_cap=retry_cap))


def test_success_on_first_attempt() -> None:
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale="ok")],
        mechanical_errors_per_attempt=[[]],
        adapter_feedback_per_attempt=[None],
    )
    outcome = _run(stubs)

    assert isinstance(outcome, ProposerCheckPassed)
    assert outcome.attempts_used == 1
    # First attempt feedback must be empty — no prior context.
    assert stubs.feedback_seen == [""]
    # Adapter check sees zero prior failed attempts on first attempt.
    assert stubs.prior_failed_attempts_seen == [0]


def test_success_after_mechanical_objection_retry() -> None:
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale="bad"), ProposerResult(rationale="good")],
        mechanical_errors_per_attempt=[["plugin/forbidden.py: outside surface"], []],
        # Adapter check only consulted when mechanical passes.
        adapter_feedback_per_attempt=[None],
    )
    outcome = _run(stubs)

    assert isinstance(outcome, ProposerCheckPassed)
    assert outcome.attempts_used == 2
    assert outcome.proposer_result.rationale == "good"
    # Second proposer attempt received the mechanical-error text as Feedback.
    assert "outside surface" in stubs.feedback_seen[1]
    assert stubs.feedback_seen[0] == ""


def test_success_after_critic_feedback_retry() -> None:
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale="r1"), ProposerResult(rationale="r2")],
        mechanical_errors_per_attempt=[[], []],
        adapter_feedback_per_attempt=["weak rationale, please tighten", None],
    )
    outcome = _run(stubs)

    assert isinstance(outcome, ProposerCheckPassed)
    assert outcome.attempts_used == 2
    assert "tighten" in stubs.feedback_seen[1]
    # Adapter sees prior_failed_attempts=0 on attempt 1, =1 on attempt 2.
    assert stubs.prior_failed_attempts_seen == [0, 1]


def test_mechanical_burnout_at_cap() -> None:
    # cap=2 → 3 total attempts; mechanical fails every time.
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale=f"r{i}") for i in range(3)],
        mechanical_errors_per_attempt=[
            ["fail1"],
            ["fail2"],
            ["fail3"],
        ],
        adapter_feedback_per_attempt=[],  # never reached
    )
    outcome = _run(stubs, retry_cap=2)

    assert isinstance(outcome, ProposerCheckBurnout)
    assert outcome.attempts_used == 3
    assert "fail3" in outcome.final_feedback
    assert outcome.proposer_result is not None
    assert outcome.proposer_result.rationale == "r2"


def test_critic_burnout_at_cap() -> None:
    # cap=2 → 3 total attempts; mechanical always passes, critic always blocks.
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale=f"r{i}") for i in range(3)],
        mechanical_errors_per_attempt=[[], [], []],
        adapter_feedback_per_attempt=["bad1", "bad2", "bad3"],
    )
    outcome = _run(stubs, retry_cap=2)

    assert isinstance(outcome, ProposerCheckBurnout)
    assert outcome.attempts_used == 3
    assert outcome.final_feedback == "bad3"


def test_mechanical_then_critic_interleaved_retries() -> None:
    # cap=3 → 4 attempts allowed.
    # Attempt 1: mechanical fails → retry
    # Attempt 2: mechanical passes, critic blocks → retry
    # Attempt 3: mechanical fails again → retry
    # Attempt 4: clean → pass
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale=f"r{i}") for i in range(4)],
        mechanical_errors_per_attempt=[
            ["surface1"],
            [],
            ["surface2"],
            [],
        ],
        adapter_feedback_per_attempt=[
            "critic-feedback",  # only consulted on attempts where mechanical passed
            None,
        ],
    )
    outcome = _run(stubs, retry_cap=3)

    assert isinstance(outcome, ProposerCheckPassed)
    assert outcome.attempts_used == 4
    # Feedback delivered on each retry tells the proposer what to fix.
    assert stubs.feedback_seen[0] == ""
    assert "surface1" in stubs.feedback_seen[1]
    assert "critic-feedback" in stubs.feedback_seen[2]
    assert "surface2" in stubs.feedback_seen[3]


def test_mechanical_and_critic_share_one_budget() -> None:
    # cap=1 → 2 attempts. Attempt 1 mechanical-fails, attempt 2 critic-fails.
    # Both share the same budget — the second fail (critic) is burnout.
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale="r0"), ProposerResult(rationale="r1")],
        mechanical_errors_per_attempt=[["m"], []],
        adapter_feedback_per_attempt=["c"],
    )
    outcome = _run(stubs, retry_cap=1)

    assert isinstance(outcome, ProposerCheckBurnout)
    assert outcome.attempts_used == 2
    # The critic objection is the last feedback that would have been retried.
    assert outcome.final_feedback == "c"


def test_schema_error_recovers_within_budget() -> None:
    """A single StructuredOutputError is folded into a Feedback retry — the
    next attempt succeeds without exhausting the budget (PRD #17 Slice 2)."""
    schema_err = StructuredOutputError(
        "bad",
        last_raw_output='{"partial":1}',
        validation_error="missing required field 'rationale'",
    )
    stubs = _Stubs(
        proposer_results=[schema_err, ProposerResult(rationale="recovered")],
        mechanical_errors_per_attempt=[[]],
        adapter_feedback_per_attempt=[None],
    )
    outcome = _run(stubs, retry_cap=2)

    assert isinstance(outcome, ProposerCheckPassed)
    assert outcome.attempts_used == 2
    assert outcome.proposer_result.rationale == "recovered"
    # The retry attempt's Feedback carries the validation error verbatim.
    assert "missing required field" in stubs.feedback_seen[1]


def test_schema_error_burnout_returns_schema_failed_reason() -> None:
    """Persistent StructuredOutputError → ProposerCheckBurnout(reason=
    'schema_failed') so the executor can dispatch RoleMalformedPayload."""
    schema_err = StructuredOutputError(
        "bad",
        last_raw_output='{"raw":"output"}',
        validation_error="schema mismatch",
    )
    stubs = _Stubs(
        proposer_results=[schema_err, schema_err, schema_err],
        mechanical_errors_per_attempt=[],  # never reached — agent never returned
        adapter_feedback_per_attempt=[],
    )
    outcome = _run(stubs, retry_cap=2)

    assert isinstance(outcome, ProposerCheckBurnout)
    assert outcome.reason == "schema_failed"
    assert outcome.attempts_used == 3
    assert outcome.last_raw_output == '{"raw":"output"}'
    assert outcome.proposer_result is None
    assert "schema mismatch" in outcome.final_feedback


def test_zero_retry_cap_means_one_attempt_only() -> None:
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale="r0"), ProposerResult(rationale="r1")],
        mechanical_errors_per_attempt=[["fail"]],
        adapter_feedback_per_attempt=[],
    )
    outcome = _run(stubs, retry_cap=0)

    assert isinstance(outcome, ProposerCheckBurnout)
    assert outcome.attempts_used == 1
    # Second proposer call must not have happened.
    assert len(stubs.feedback_seen) == 1


@pytest.mark.parametrize("retry_cap", [0, 1, 2, 5])
def test_first_attempt_pass_skips_retries(retry_cap: int) -> None:
    """Whatever the cap, a clean first attempt yields ProposerCheckPassed at attempts_used=1."""
    stubs = _Stubs(
        proposer_results=[ProposerResult(rationale="ok")],
        mechanical_errors_per_attempt=[[]],
        adapter_feedback_per_attempt=[None],
    )
    outcome = _run(stubs, retry_cap=retry_cap)

    assert isinstance(outcome, ProposerCheckPassed)
    assert outcome.attempts_used == 1
