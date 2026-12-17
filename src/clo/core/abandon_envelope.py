"""Codec for abandoned-iteration commit bodies (PRD #16 Slice 5).

Abandoned iterations serialize their full diagnostic payload as a fenced
JSON block in the commit body, keyed on the ``reason`` discriminator. The
``CLO-Outcome: abandoned`` and ``CLO-Abandoned: <reason>`` trailers continue
to live alongside the JSON for cheap routing — the JSON carries the
structured detail that ``clo show``, ``clo history``, and forensic
tooling consume programmatically.

Transient-error reasons are explicitly **not** part of this union — those
halt the chain (issue #17) and never produce abandoned commits.

The pydantic schemas live in :mod:`clo.models.abandon_envelope` so that
``ExperimentRecord`` (also a model) can carry the typed payload without
crossing the models→core layer boundary. This module owns the on-disk
encoding (``write``) and the parser (``read``).
"""

from __future__ import annotations

import re
from collections import Counter

from clo.models.abandon_envelope import (
    ENVELOPE_ADAPTER,
    AbandonedEnvelope,
    AbandonStage,
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
    RoleMalformedReason,
)
from clo.models.agents import FailureAnalysis

__all__ = [
    "ENVELOPE_ADAPTER",
    "AbandonEnvelopeDecodeError",
    "AbandonStage",
    "AbandonedEnvelope",
    "ProposerCheckBurnoutPayload",
    "RepairBurnoutPayload",
    "RoleMalformedPayload",
    "RoleMalformedReason",
    "abandon_stage",
    "read",
    "release_envelope",
    "write",
]


_FENCE_TAG = "clo-abandon-envelope"
_FENCE_RE = re.compile(rf"```{_FENCE_TAG}\s*\n(.*?)\n```", re.DOTALL)


class AbandonEnvelopeDecodeError(ValueError):
    """Raised when a commit body lacks a parseable abandon envelope.

    Prose-only abandoned commits without a fenced envelope trigger this —
    callers that need to handle them should catch it and fall back to the
    ``CLO-Abandoned`` trailer.
    """


_STAGE_BY_REASON: dict[str, AbandonStage] = {
    "planner_malformed": "plan",
    "proposer_malformed": "propose",
    "proposer_check_burnout": "check",
    "success_evaluator_malformed": "evaluate_success",
    "lesson_malformed": "evaluate_success",
    "failure_evaluator_malformed": "evaluate_failure",
    "repair_burnout": "repair",
}


def abandon_stage(reason: str) -> AbandonStage | None:
    """Stage at which an abandon reason stopped the iteration; ``None`` if unknown."""
    return _STAGE_BY_REASON.get(reason)


def release_envelope(envelope: AbandonedEnvelope) -> AbandonedEnvelope:
    """Return the releasable form of an envelope: counts kept, content emptied.

    Pure. Empties every field that can hold the rejected edit or model output
    (objections, prose, raw output, failure diagnosis and directions).
    """
    if isinstance(envelope, ProposerCheckBurnoutPayload):
        counts = dict(envelope.objection_counts)
        if envelope.objections:
            counts = dict(Counter(o.severity for o in envelope.objections))
        return ProposerCheckBurnoutPayload(
            objections=[],
            objection_counts=counts,
            llm_prose="",
            proposer_attempts=envelope.proposer_attempts,
        )
    if isinstance(envelope, RepairBurnoutPayload):
        return RepairBurnoutPayload(
            final_failure=FailureAnalysis(
                diagnosis="",
                repair_target=envelope.final_failure.repair_target,
                repair_direction=None,
                revise_direction=None,
            ),
            repair_attempts=envelope.repair_attempts,
        )
    return RoleMalformedPayload(
        reason=envelope.reason, last_raw_output="", retry_count=envelope.retry_count
    )


def write(payload: AbandonedEnvelope) -> str:
    """Render the abandoned-iteration commit body — fenced JSON only.

    Trailers (``CLO-Outcome: abandoned``, ``CLO-Abandoned: <reason>``,
    ``CLO-Run``, ``CLO-Experiment``, optional ``CLO-Output-Dir``) are owned
    by ``commit_abandoned`` in :mod:`clo.core.git_ops` and appended around
    this body.
    """
    body = ENVELOPE_ADAPTER.dump_json(payload, indent=2).decode()
    return f"```{_FENCE_TAG}\n{body}\n```"


def read(commit_message: str) -> AbandonedEnvelope:
    """Extract the discriminated-union payload from a commit message.

    Raises :class:`AbandonEnvelopeDecodeError` for messages with no fenced
    block or with malformed JSON.
    """
    match = _FENCE_RE.search(commit_message)
    if match is None:
        raise AbandonEnvelopeDecodeError(f"No `{_FENCE_TAG}` fenced block found in commit message")
    try:
        return ENVELOPE_ADAPTER.validate_json(match.group(1))
    except Exception as exc:  # pydantic ValidationError or json error
        raise AbandonEnvelopeDecodeError(f"Failed to decode abandon envelope: {exc}") from exc
