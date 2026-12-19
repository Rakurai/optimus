"""An SDK failure that produces no result halts the run (slice 95; R1 to R3).

A failed SDK connection, a CLI process failure or an unreadable response at startup, on the query
or while receiving a turn, with no more specific classification, ends ``clo optimize`` as a halt of
kind ``unclassified``: exit 2, code ``conversation_halt``, ``details.halt_kind``. The exception text
(an exit code's stderr, a decode error's line) is never shown, nothing is retried, and no slot is
consumed.

Faults are injected at the SDK boundary: a ``ClaudeSDKClient`` whose ``connect``, ``query`` or
``receive_response`` raises a real SDK error class. The loop-level scenarios run the real loop and
the real CLI (against the loopback stub gateway of ``tests/scripted_run.py``) for every
conversation that is not made to fail, so a first experiment commits before a later one fails.
Tests never leave the machine.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterable, AsyncIterator, Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from unittest.mock import patch

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    CLINotFoundError,
    ProcessError,
)

from clo.core.audit import AuditLog
from clo.core.conversation import TurnFailed, open_conversation
from clo.core.endpoint import Endpoint
from tests.git_helpers import get_head_sha
from clo.core.release import OpeningFeedback, release
from clo.core.run_loop import RunResult
from clo.models.policy import OptimizerConfig
from tests.git_record_support import Plugin, seed_plugin, steps, worktree_paths
from tests.scripted_run import (
    ScriptedRun,
    child_pids,
    configure_optimizer,
    optimize_api,
    scripted_run,
)

RUN = "run-sdk-fault"
WATCHDOG = 90
PATIENCE = 30
"""Seconds a failure that needs no retry and no deadline may take."""

SECRET = "SECRET-STDERR-MARKER-7f3a"
"""Raw exception text. It must appear nowhere the run reports, records or logs."""

Stage = Literal["connect", "query", "receive", "mid_stream", "disconnect"]
STAGES: list[Stage] = ["connect", "query", "receive"]
"""The stages a conversation fails at before it has a reply."""
Fault = Callable[[], Exception]


def _process_error() -> Exception:
    return ProcessError("Command failed", exit_code=1, stderr=SECRET)


def _not_found() -> Exception:
    return CLINotFoundError(f"Claude Code not found: {SECRET}")


"""Each SDK error class, failing at the query stage."""

FAILURES = [
    pytest.param(stage, _process_error, id=f"{stage}-process_error") for stage in STAGES
]
"""Each place the SDK failure is caught, with one error class."""


def _turn() -> object:
    return release(OpeningFeedback(primary_metric="score", direction="maximize"))


# --- the SDK boundary, no loop ---------------------------------------------------------------


class _Boundary:
    """A client double: the named stage raises, and ``disconnect`` raises when asked to."""

    def __init__(
        self,
        stage: Stage | None,
        error: BaseException | None,
        *,
        disconnect_error: BaseException | None = None,
    ) -> None:
        self.stage = stage
        self.error = error
        self.disconnect_error = disconnect_error
        self.disconnected = False

    async def connect(self) -> None:
        if self.stage == "connect":
            raise cast(BaseException, self.error)

    async def query(self, _text: str) -> None:
        if self.stage == "query":
            raise cast(BaseException, self.error)

    async def receive_response(self) -> AsyncIterator[object]:
        if self.stage == "mid_stream":
            yield AssistantMessage([], "model")
        if self.stage in ("receive", "mid_stream"):
            raise cast(BaseException, self.error)

    async def disconnect(self) -> None:
        self.disconnected = True
        if self.disconnect_error is not None:
            raise self.disconnect_error


def _boundary(client: _Boundary) -> AbstractContextManager[Any]:
    return patch("clo.core.conversation.ClaudeSDKClient", lambda _options: client)


def _optimizer(tmp_path: Path) -> OptimizerConfig:
    return OptimizerConfig(config_dir=tmp_path / "cfg", turn_deadline_seconds=30)


async def _converse(tmp_path: Path, body: BaseException | None = None) -> None:
    """Open a conversation on ``tmp_path`` and send one turn, or raise ``body`` inside it."""
    async with open_conversation(
        tmp_path,
        endpoint=Endpoint(name="default", api_key="synthetic"),
        optimizer=_optimizer(tmp_path),
        audit=AuditLog(tmp_path, RUN),
        experiment_id="exp-001",
    ) as conversation:
        if body is not None:
            raise body
        await conversation.send(_turn())  # type: ignore[arg-type]


def _converse_with(client: _Boundary, tmp_path: Path, body: BaseException | None = None) -> None:
    with _boundary(client):
        asyncio.run(_converse(tmp_path, body))


class TestAnSdkFailureWithNoResultIsAnUnclassifiedHalt:
    """R1: the conversation reports the failure as a turn that ended without a reply, halt kind
    ``unclassified``, whichever stage failed and whichever SDK error class carried it."""

    @pytest.mark.parametrize(("stage", "fault"), FAILURES)
    def test_the_failure_is_a_halt_that_hides_the_exception_text(
        self, tmp_path: Path, stage: Stage, fault: Fault
    ) -> None:
        client = _Boundary(stage, fault())

        with pytest.raises(TurnFailed) as caught:
            _converse_with(client, tmp_path)

        assert caught.value.halt_kind == "unclassified"
        assert SECRET not in str(caught.value)
        assert SECRET not in caught.value.subtype


# --- the run and the command ----------------------------------------------------------------


class _FaultyClient(ClaudeSDKClient):
    """The real client, except that the ``fail_on``-th conversation fails at ``stage``."""

    opened = 0
    fail_on = 0
    stage: Stage = "query"
    fault: Fault = staticmethod(_process_error)

    def __init__(self, options: ClaudeAgentOptions | None = None) -> None:
        super().__init__(options)
        type(self).opened += 1
        self._failing = type(self).opened == type(self).fail_on

    async def connect(self, prompt: str | AsyncIterable[dict[str, Any]] | None = None) -> None:
        if self._failing and self.stage == "connect":
            raise self.fault()
        await super().connect(prompt)

    async def query(self, prompt: str | AsyncIterable[dict[str, Any]], session_id: str = "default") -> None:
        if self._failing and self.stage == "query":
            raise self.fault()
        await super().query(prompt, session_id)

    async def disconnect(self) -> None:
        await super().disconnect()
        if self._failing and self.stage == "disconnect":
            raise self.fault()

    async def receive_response(self) -> AsyncIterator[Any]:
        if self._failing and self.stage == "receive":
            raise self.fault()
        async for message in super().receive_response():
            yield message
            if self._failing and self.stage == "mid_stream":
                raise self.fault()


def _faulty(fail_on: int, stage: Stage, fault: Fault) -> AbstractContextManager[Any]:
    """Make the ``fail_on``-th conversation of the run fail at ``stage`` with ``fault()``."""

    class Client(_FaultyClient):
        opened = 0

    Client.fail_on = fail_on
    Client.stage = stage
    Client.fault = staticmethod(fault)
    return patch("clo.core.conversation.ClaudeSDKClient", Client)


@dataclass
class Ending:
    plugin: Plugin
    run: ScriptedRun
    result: RunResult | None
    escaped: Exception | None
    elapsed: float
    head: str
    children_left: set[str]
    config_dir: Path
    stage: Stage
    fail_on: int

    def finished(self) -> RunResult:
        assert self.result is not None, f"the exception escaped the run: {self.escaped!r}"
        return self.result


def _children_gone(before: set[str]) -> set[str]:
    deadline = time.monotonic() + 5
    left = child_pids() - before
    while left and time.monotonic() < deadline:
        time.sleep(0.2)
        left = child_pids() - before
    return left


def _play(root: Path, stage: Stage, fault: Fault, fail_on: int) -> Ending:
    plugin = seed_plugin(root / "p", max_iterations=2, max_abandoned=1)
    config = root / "cfg"
    configure_optimizer(plugin, f"config_dir: {config}")
    head = get_head_sha(cwd=plugin.repo)
    before = child_pids()
    started = time.monotonic()
    with (
        scripted_run(
            plugin,
            {"exp-001": [steps(7)], "exp-002": [steps(5)]},
            watchdog_seconds=WATCHDOG,
        ) as run,
        _faulty(fail_on, stage, fault),
    ):
        result: RunResult | None = None
        escaped: Exception | None = None
        try:
            result = optimize_api(plugin, RUN)
        except Exception as exc:
            escaped = exc
    elapsed = time.monotonic() - started
    return Ending(
        plugin, run, result, escaped, elapsed, head, _children_gone(before), config,
        stage, fail_on,
    )


def _nothing_left_behind(ending: Ending) -> None:
    plugin = ending.plugin
    assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
    assert [p for p in (plugin.repo / ".clo-worktrees").glob("*") if p.name != "run.lock"] == []
    assert get_head_sha(cwd=plugin.repo) == ending.head
    assert list(ending.config_dir.iterdir()) == []
    assert ending.children_left == set()


SCENARIOS = [
    pytest.param(("connect", _not_found, 1), id="startup_cli_not_found"),
    pytest.param(("mid_stream", _process_error, 2), id="second_experiment_mid_stream_process_error"),
]


