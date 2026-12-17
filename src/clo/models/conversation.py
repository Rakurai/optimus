"""Models for the conversation loop: the structured reply and the adapter Check context."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from clo.models.manifest import Manifest
from clo.models.policy import Policy


class TurnReply(BaseModel):
    """The one structured-output shape the experimenter conversation returns on every turn.

    Proposing turns fill ``hypothesis`` (or set ``stop``); the evaluation turn fills ``lesson``.
    The loop validates the fields required for each turn kind.
    """

    model_config = ConfigDict(extra="forbid")

    hypothesis: str = ""
    stop: bool = False
    lesson: str = ""


class CheckContext(BaseModel):
    """What the loop tells an adapter's ``check`` about the candidate under review."""

    model_config = ConfigDict(frozen=True)

    worktree_path: Path
    manifest: Manifest
    policy: Policy
    run_id: str
    experiment_id: str
    attempt: int
