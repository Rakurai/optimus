"""Robustness of the conversation seams (slice: bounds and exits; R7).

No CLI and no gateway: a fake client at the SDK boundary and an audit log that cannot write. A turn
that ends in a cancellation or a failure must reach its caller as that cancellation or failure,
whatever the audit hook does in the ``finally`` of the turn.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

import pytest
from claude_agent_sdk import ClaudeSDKClient

from clo.core.audit import AuditLog
from clo.core.conversation import Conversation, TurnFailed
from clo.core.release import OpeningFeedback, release


class _BrokenAudit(AuditLog):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path, "run-audit")

    def append(self, **_record: object) -> None:  # type: ignore[override]
        raise OSError("the audit log cannot be written")


class _EndsWith:
    """A client whose ``query`` ends the turn with ``error``."""

    def __init__(self, error: BaseException) -> None:
        self._error = error

    async def query(self, _text: str) -> None:
        raise self._error


def _conversation(tmp_path: Path, error: BaseException) -> Conversation:
    return Conversation(
        cast(ClaudeSDKClient, _EndsWith(error)),
        audit=_BrokenAudit(tmp_path),
        experiment_id="exp-001",
        endpoint_name="default",
        deadline_seconds=30,
    )


def _send(conversation: Conversation) -> None:
    turn = release(OpeningFeedback(primary_metric="score", direction="maximize"))
    asyncio.run(conversation.send(turn))


def test_an_audit_failure_cannot_replace_a_cancellation(tmp_path: Path) -> None:
    conversation = _conversation(tmp_path, asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        _send(conversation)


def test_an_audit_failure_cannot_replace_a_failed_turn(tmp_path: Path) -> None:
    conversation = _conversation(tmp_path, TurnFailed("error_during_execution", False))

    with pytest.raises(TurnFailed) as caught:
        _send(conversation)

    assert caught.value.subtype == "error_during_execution"
