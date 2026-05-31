"""Discriminated-union schemas for abandoned-iteration commit bodies.

Lives in ``models/`` so that any layer (``core``, ``adapters``, ``cli``,
tests) can construct or consume an envelope without crossing layer
boundaries. Encoding/decoding is in :mod:`clo.core.abandon_envelope`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from clo.models.agents import FailureAnalysis


class ProposerCheckObjection(BaseModel):
    """Objection emitted by an adapter's ``proposer_precheck`` hook (and by
    the framework-floor mechanical pre-check rendered through the same shape).

    Schema is intentionally minimal: ``severity`` + ``message``. Platform
    adapters render any structured detail (frozen-key violations, freeze-list
    drift, node renumber) into ``message``. ``high`` severity blocks the
    proposer; medium/low are recorded but do not stop progression.
    """

    severity: Literal["high", "medium", "low"]
    message: str


class ProposerCheckBurnoutPayload(BaseModel):
    """Proposer Role's Check stage exhausted its retry budget."""

    reason: Literal["proposer_check_burnout"] = "proposer_check_burnout"
    objections: list[ProposerCheckObjection] = Field(default_factory=list)
    llm_prose: str = ""
    proposer_attempts: int = 0


class RepairBurnoutPayload(BaseModel):
    """Failure evaluator hit ``repair_attempts_cap`` and abandoned the chain."""

    reason: Literal["repair_burnout"] = "repair_burnout"
    final_failure: FailureAnalysis
    repair_attempts: int = 0


RoleMalformedReason = Literal[
    "proposer_malformed",
    "success_evaluator_malformed",
    "failure_evaluator_malformed",
    "planner_malformed",
    "memory_summarizer_malformed",
]


class RoleMalformedPayload(BaseModel):
    """An LLM role returned no parseable output — abandon with the raw text."""

    reason: RoleMalformedReason
    last_raw_output: str = ""
    retry_count: int = 0


AbandonedEnvelope = Annotated[
    ProposerCheckBurnoutPayload | RepairBurnoutPayload | RoleMalformedPayload,
    Field(discriminator="reason"),
]

ENVELOPE_ADAPTER: TypeAdapter[AbandonedEnvelope] = TypeAdapter(AbandonedEnvelope)
