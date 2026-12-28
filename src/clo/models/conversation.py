"""Models the adapter ``check`` receives and returns."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from clo.models.manifest import Manifest
from clo.models.policy import Policy


class CheckContext(BaseModel):
    """What the caller tells an adapter's ``check`` about the candidate under review."""

    model_config = ConfigDict(frozen=True)

    worktree_path: Path
    manifest: Manifest
    policy: Policy
    run_id: str
    experiment_id: str
    attempt: int


class CheckObjection(BaseModel):
    """One objection to a candidate, from the framework floor or an adapter's ``check``.

    ``severity`` is advisory detail for the reader; every objection goes back to the
    conversation and counts against ``check_retry_cap``.
    """

    severity: Literal["high", "medium", "low"]
    message: str
