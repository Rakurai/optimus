"""Unit tests for ``core.role_loop`` — the shared retry-with-Feedback machine.

The loop is a pure state machine: agent invocation and check stages are
passed in as callables. Tests cover every transition (first-attempt
success, schema-only retry, single-check retry, multi-check ordering,
schema burnout, check burnout, shared budget) without touching git, the
filesystem, or any LLM.

Proposer-specific executor wiring lives in
``test_agents.py::TestProposerRoleCheckStage``; this file tests the
generic primitive every Role shares.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from clo.core.role_loop import (
    RoleCheckBurnout,
    RolePassed,
    RoleSchemaBurnout,
    run_role_loop,
)
from clo.llm import StructuredOutputError


@dataclass
class _ResultStub:
    tag: str = "ok"


@dataclass
class _Stubs:
    """Records what the loop saw and supplies canned per-attempt responses.

    Each ``run_agent`` entry is either a ``_ResultStub`` (success) or a
    ``BaseException`` (raised by the stub). Each ``check_returns_per_attempt``
    entry is a list parallel to ``checks`` listing what each stage returns
    on that attempt.
    """

    agent_responses: list[_ResultStub | BaseException]
    check_returns_per_attempt: list[list[str | None]]
    feedback_seen: list[str] = field(default_factory=list)
    check_calls: list[tuple[int, int]] = field(default_factory=list)
    """``(attempt_idx, stage_idx)`` per check invocation, in order."""

    async def run_agent(self, feedback: str) -> _ResultStub:
        self.feedback_seen.append(feedback)
        idx = len(self.feedback_seen) - 1
        entry = self.agent_responses[idx]
        if isinstance(entry, BaseException):
            raise entry
        return entry

    def make_check(self, stage_idx: int):
        async def check(_result: _ResultStub, prior: int) -> str | None:
            attempt_idx = prior  # prior_failed_attempts maps 1:1 to attempt index
            self.check_calls.append((attempt_idx, stage_idx))
            return self.check_returns_per_attempt[attempt_idx][stage_idx]

        return check


def _run(stubs: _Stubs, *, num_checks: int, retry_cap: int):
    checks = tuple(stubs.make_check(i) for i in range(num_checks))
    return asyncio.run(
        run_role_loop(
            run_agent=stubs.run_agent,
            checks=checks,
            schema_name="ResultStub",
            retry_cap=retry_cap,
        )
    )


def test_first_attempt_passes_with_no_checks() -> None:
    stubs = _Stubs(
        agent_responses=[_ResultStub(tag="x")],
        check_returns_per_attempt=[],
    )
    outcome = _run(stubs, num_checks=0, retry_cap=2)

    assert isinstance(outcome, RolePassed)
    assert outcome.attempts_used == 1
    assert outcome.result.tag == "x"
    # First-attempt feedback is empty by contract.
    assert stubs.feedback_seen == [""]


def test_schema_error_recovers_within_budget() -> None:
    err = StructuredOutputError(
        "bad", last_raw_output='{"raw":"x"}', validation_error="missing field"
    )
    stubs = _Stubs(
        agent_responses=[err, _ResultStub(tag="recovered")],
        check_returns_per_attempt=[[]],  # second attempt has no checks needed
    )
    outcome = _run(stubs, num_checks=0, retry_cap=2)

    assert isinstance(outcome, RolePassed)
    assert outcome.attempts_used == 2
    assert outcome.result.tag == "recovered"
    # The retry's Feedback carries the validation error verbatim.
    assert "missing field" in stubs.feedback_seen[1]


def test_schema_burnout_returns_typed_terminal() -> None:
    err = StructuredOutputError(
        "bad", last_raw_output='{"final":"raw"}', validation_error="schema mismatch"
    )
    stubs = _Stubs(
        agent_responses=[err, err, err],
        check_returns_per_attempt=[],
    )
    outcome = _run(stubs, num_checks=0, retry_cap=2)

    assert isinstance(outcome, RoleSchemaBurnout)
    assert outcome.attempts_used == 3
    assert outcome.last_raw_output == '{"final":"raw"}'
    assert "schema mismatch" in outcome.final_feedback


def test_check_objection_recovers_within_budget() -> None:
    stubs = _Stubs(
        agent_responses=[_ResultStub(tag="r0"), _ResultStub(tag="r1")],
        check_returns_per_attempt=[
            ["objection"],  # attempt 0: stage 0 blocks
            [None],  # attempt 1: clear
        ],
    )
    outcome = _run(stubs, num_checks=1, retry_cap=2)

    assert isinstance(outcome, RolePassed)
    assert outcome.attempts_used == 2
    assert outcome.result.tag == "r1"
    assert "objection" in stubs.feedback_seen[1]


def test_check_burnout_returns_last_result() -> None:
    stubs = _Stubs(
        agent_responses=[_ResultStub(tag=f"r{i}") for i in range(3)],
        check_returns_per_attempt=[["fail0"], ["fail1"], ["fail2"]],
    )
    outcome = _run(stubs, num_checks=1, retry_cap=2)

    assert isinstance(outcome, RoleCheckBurnout)
    assert outcome.attempts_used == 3
    assert "fail2" in outcome.final_feedback
    assert outcome.last_result is not None
    assert outcome.last_result.tag == "r2"


def test_first_check_short_circuits_later_stages() -> None:
    """Stage ordering matches the cost gradient: a stage that returns
    Feedback short-circuits the rest. Later stages must not run."""
    stubs = _Stubs(
        agent_responses=[_ResultStub(), _ResultStub()],
        check_returns_per_attempt=[
            ["cheap-fail", "expensive-never-run"],
            [None, None],
        ],
    )
    outcome = _run(stubs, num_checks=2, retry_cap=2)

    assert isinstance(outcome, RolePassed)
    # Attempt 0: only stage 0 ran. Attempt 1: both stages ran (both passed).
    assert stubs.check_calls == [(0, 0), (1, 0), (1, 1)]


def test_schema_and_check_share_one_budget() -> None:
    """A schema retry and a check retry both consume the same cap."""
    err = StructuredOutputError("bad", validation_error="x")
    stubs = _Stubs(
        agent_responses=[err, _ResultStub(tag="r1")],
        check_returns_per_attempt=[[], ["check-fail"]],
    )
    # cap=1 → 2 attempts. Attempt 0: schema fail (consumes the retry).
    # Attempt 1: check fails → no budget left → check burnout.
    outcome = _run(stubs, num_checks=1, retry_cap=1)

    assert isinstance(outcome, RoleCheckBurnout)
    assert outcome.attempts_used == 2
    assert "check-fail" in outcome.final_feedback


def test_zero_retry_cap_means_one_attempt_only() -> None:
    stubs = _Stubs(
        agent_responses=[_ResultStub(), _ResultStub()],
        check_returns_per_attempt=[["fail"]],
    )
    outcome = _run(stubs, num_checks=1, retry_cap=0)

    assert isinstance(outcome, RoleCheckBurnout)
    assert outcome.attempts_used == 1
    assert len(stubs.feedback_seen) == 1


@pytest.mark.parametrize("retry_cap", [0, 1, 2, 5])
def test_clean_first_attempt_uses_one_attempt_regardless_of_cap(retry_cap: int) -> None:
    stubs = _Stubs(
        agent_responses=[_ResultStub()],
        check_returns_per_attempt=[[None]],
    )
    outcome = _run(stubs, num_checks=1, retry_cap=retry_cap)

    assert isinstance(outcome, RolePassed)
    assert outcome.attempts_used == 1


def test_prior_failed_attempts_passed_to_checks() -> None:
    """Each check receives ``prior_failed_attempts`` so stateful adapters
    (e.g. an escalating critic) can react to retry pressure."""
    stubs = _Stubs(
        agent_responses=[_ResultStub(), _ResultStub()],
        check_returns_per_attempt=[["block"], [None]],
    )
    _run(stubs, num_checks=1, retry_cap=2)

    # Attempt 0: prior_failed=0. Attempt 1: prior_failed=1.
    assert stubs.check_calls == [(0, 0), (1, 0)]
