from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class FailureAnalysis(BaseModel):
    diagnosis: str
    repair_target: Literal["repair", "revise"]
    repair_direction: str | None = None  # populated when repair_target == "repair"
    revise_direction: str | None = None  # populated when repair_target == "revise"


class SuccessAnalysis(BaseModel):
    lesson: str
    success_summary: str


class ExperimentPlan(BaseModel):
    hypothesis: str
    target_surfaces: list[str] = Field(default_factory=list)
    change_strategy: str = ""
    expected_impact: str = ""
    stop_recommendation: bool = False
    stop_reason: str | None = None


class ProposerResult(BaseModel):
    """Free-text rationale of a proposal.

    Per ADR-0007, the conversation edits the iteration worktree directly; the
    diff is the source of truth for *what* changed, the rationale for *why*.
    """

    rationale: str = ""
