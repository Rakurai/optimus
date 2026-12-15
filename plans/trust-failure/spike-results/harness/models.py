"""Shapes the harness mirrors from the Optimus source, so failures read like the real ones.

Mirrored, not imported: this project does not depend on `clo`.
- `SuccessAnalysis`, `FailureAnalysis`: `src/clo/models/agents.py` lines 8-18.
- `RoleMalformedPayload`: `src/clo/models/abandon_envelope.py` lines 56-61.
- `write_envelope`: `src/clo/core/abandon_envelope.py` (`write`, fence tag `clo-abandon-envelope`).
- `envelope_diagnosis`: `src/clo/models/abandon_envelope.py`, the `RoleMalformedPayload` branch.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

FENCE_TAG = "clo-abandon-envelope"


class SuccessAnalysis(BaseModel):
    lesson: str
    success_summary: str


class FailureAnalysis(BaseModel):
    diagnosis: str
    repair_target: Literal["repair", "revise"]
    repair_direction: str | None = None
    revise_direction: str | None = None


class RoleMalformedPayload(BaseModel):
    reason: Literal["success_evaluator_malformed", "failure_evaluator_malformed"]
    last_raw_output: str = ""
    retry_count: int = 0


def write_envelope(payload: RoleMalformedPayload) -> str:
    return f"```{FENCE_TAG}\n{payload.model_dump_json(indent=2)}\n```"


def envelope_diagnosis(payload: RoleMalformedPayload) -> str:
    snippet = payload.last_raw_output[:200].replace("\n", " ").strip()
    if snippet:
        return f"{payload.reason}: no parseable output (raw: {snippet})"
    return f"{payload.reason}: no parseable output."
