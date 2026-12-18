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
from claude_agent_sdk import AssistantMessage, ClaudeSDKClient, ResultMessage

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


class _Replies:
    """A client whose turn yields the given SDK messages."""

    def __init__(self, *messages: object) -> None:
        self._messages = messages

    async def query(self, _text: str) -> None:
        return None

    async def receive_response(self):  # type: ignore[no-untyped-def]
        for message in self._messages:
            yield message


def _result(subtype: str, *, is_error: bool, structured: object = None) -> ResultMessage:
    return ResultMessage(subtype, 1, 1, is_error, 1, "session", structured_output=structured)


def _failed(error: str | None, *messages: object) -> TurnFailed:
    tail = [AssistantMessage([], "model", error=error)] if error else []  # type: ignore[arg-type]
    conversation = Conversation(
        cast(ClaudeSDKClient, _Replies(*tail, *messages)),
        audit=AuditLog(Path("."), "unused"),
        experiment_id="exp-001",
        endpoint_name="default",
        deadline_seconds=30,
    )
    turn = release(OpeningFeedback(primary_metric="score", direction="maximize"))
    with pytest.raises(TurnFailed) as caught:
        asyncio.run(conversation.send(turn))
    return caught.value


CLASSIFIED = [
    ("api_failure", "unknown", _result("success", is_error=True), "api_error"),
    (
        "authentication",
        "authentication_failed",
        _result("success", is_error=True),
        "authentication_failed",
    ),
    (
        "interrupted_stream",
        None,
        _result("error_during_execution", is_error=False),
        "interrupted_stream",
    ),
    ("unknown_subtype", None, _result("error_something_new", is_error=False), "unclassified"),
    (
        "structured_output_retry_limit",
        None,
        _result("error_max_structured_output_retries", is_error=True),
        None,
    ),
    ("turn_limit", None, _result("error_max_turns", is_error=False), None),
    ("no_structured_output", None, _result("success", is_error=False), None),
    ("invalid_structured_output", None, _result("success", is_error=False, structured=5), None),
]


@pytest.mark.parametrize(
    ("error", "result", "halt_kind"),
    [c[1:] for c in CLASSIFIED],
    ids=[c[0] for c in CLASSIFIED],
)
def test_a_turn_is_classified_from_its_result_and_the_assistant_error_never_from_subtype_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: str | None, result: object,
    halt_kind: str | None,
) -> None:
    """R3. ``halt_kind`` is ``None`` for a missing or malformed reply, which the loop abandons."""
    monkeypatch.chdir(tmp_path)

    failure = _failed(error, result)

    assert failure.halt_kind == halt_kind


def test_a_stream_that_ends_without_a_result_is_an_unclassified_halt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2: a usable reply needs a result. Messages without one end the turn as a halt."""
    monkeypatch.chdir(tmp_path)

    failure = _failed(None, AssistantMessage([], "model"))

    assert (failure.subtype, failure.halt_kind) == ("no_result", "unclassified")
