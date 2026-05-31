"""Round-trip and edge-case tests for the abandon-envelope codec.

PRD #16 Slice 5 — write(payload) → read(message) yields the original payload
exactly for each variant of the discriminated union. Pre-cutover prose-only
abandoned commits raise :class:`AbandonEnvelopeDecodeError` so callers can
fall back to the trailer.
"""

from __future__ import annotations

import pytest

from clo.core.abandon_envelope import (
    AbandonEnvelopeDecodeError,
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
    read,
    write,
)
from clo.models.abandon_envelope import ProposerCheckObjection
from clo.models.agents import FailureAnalysis


def _wrap(body: str) -> str:
    """Wrap an envelope body the way ``commit_abandoned`` does, so we
    exercise the parser against a realistic commit message shape."""
    return (
        "clo-abandoned: exp-001 (some-reason)\n\n"
        f"{body}\n\n"
        "CLO-Run: run-1\nCLO-Experiment: exp-001\n"
        "CLO-Outcome: abandoned\nCLO-Abandoned: some-reason"
    )


class TestRoundTrip:
    def test_proposer_check_burnout(self) -> None:
        original = ProposerCheckBurnoutPayload(
            objections=[
                ProposerCheckObjection(severity="high", message="freeze-list violation"),
                ProposerCheckObjection(severity="medium", message="naming drift"),
            ],
            llm_prose="Critic still unhappy after 3 attempts.",
            proposer_attempts=3,
        )
        decoded = read(_wrap(write(original)))
        assert decoded == original

    def test_repair_burnout(self) -> None:
        original = RepairBurnoutPayload(
            final_failure=FailureAnalysis(
                diagnosis="loop never converged",
                repair_target="repair",
                repair_direction="try a different approach",
            ),
            repair_attempts=3,
        )
        decoded = read(_wrap(write(original)))
        assert decoded == original

    def test_role_malformed(self) -> None:
        original = RoleMalformedPayload(
            reason="failure_evaluator_malformed",
            last_raw_output="<not valid json>{",
            retry_count=2,
        )
        decoded = read(_wrap(write(original)))
        assert decoded == original


class TestBackwardCompat:
    def test_prose_only_commit_raises_decode_error(self) -> None:
        legacy_message = (
            "clo-abandoned: exp-001 (repair-burnout)\n\n"
            "Reason: repair-burnout\n\n"
            "Diagnosis:\n3 repair attempts all failed\n\n"
            "CLO-Run: run-1\nCLO-Experiment: exp-001\n"
            "CLO-Outcome: abandoned\nCLO-Abandoned: repair-burnout"
        )
        with pytest.raises(AbandonEnvelopeDecodeError):
            read(legacy_message)

    def test_malformed_json_raises_decode_error(self) -> None:
        message = (
            "clo-abandoned: exp-001 (oops)\n\n"
            "```clo-abandon-envelope\n{not valid json}\n```\n\n"
            "CLO-Outcome: abandoned"
        )
        with pytest.raises(AbandonEnvelopeDecodeError):
            read(message)
