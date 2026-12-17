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
import json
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
    CLIConnectionError,
    CLIJSONDecodeError,
    CLINotFoundError,
    ProcessError,
)
from click.testing import Result

from clo.core.audit import AuditLog
from clo.core.conversation import TurnFailed, open_conversation
from clo.core.endpoint import Endpoint
from clo.core.git_ops import get_experiment_log, get_head_sha
from clo.core.release import OpeningFeedback, release
from clo.core.run_loop import ConversationHalt, RunResult
from clo.messages import IterationCommitted
from clo.models.experiment import CompletionReason, RunStatus
from clo.models.policy import OptimizerConfig
from tests.git_record_support import Plugin, experiment_branch, seed_plugin, steps, worktree_paths
from tests.scripted_run import (
    ScriptedRun,
    child_pids,
    configure_optimizer,
    optimize_api,
    optimize_cli,
    scripted_run,
)

RUN = "run-sdk-fault"
WATCHDOG = 90
PATIENCE = 30
"""Seconds a failure that needs no retry and no deadline may take."""

SECRET = "SECRET-STDERR-MARKER-7f3a"
"""Raw exception text. It must appear nowhere the run reports, records or logs."""

Stage = Literal["connect", "query", "receive", "mid_stream"]
Fault = Callable[[], Exception]


def _process_error() -> Exception:
    return ProcessError("Command failed", exit_code=1, stderr=SECRET)


def _connection_error() -> Exception:
    return CLIConnectionError(f"not ready: {SECRET}")


def _not_found() -> Exception:
    return CLINotFoundError(f"Claude Code not found: {SECRET}")


def _decode_error() -> Exception:
    return CLIJSONDecodeError(f'{{"broken": "{SECRET}', ValueError(SECRET))


FAULTS = [
    pytest.param(_process_error, id="process_error"),
    pytest.param(_connection_error, id="connection_error"),
    pytest.param(_not_found, id="cli_not_found"),
    pytest.param(_decode_error, id="json_decode_error"),
]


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


def _audit_lines(tmp_path: Path) -> list[dict[str, object]]:
    path = tmp_path / "clo" / "output" / RUN / "audit.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


STAGES: list[Stage] = ["connect", "query", "receive", "mid_stream"]


class TestAnSdkFailureWithNoResultIsAnUnclassifiedHalt:
    """R1: the conversation reports the failure as a turn that ended without a reply, halt kind
    ``unclassified``, whichever stage failed and whichever SDK error class carried it."""

    @pytest.mark.parametrize("stage", STAGES)
    @pytest.mark.parametrize("fault", FAULTS)
    def test_the_failure_is_a_halt_that_hides_the_exception_text(
        self, tmp_path: Path, stage: Stage, fault: Fault
    ) -> None:
        client = _Boundary(stage, fault())

        with pytest.raises(TurnFailed) as caught:
            _converse_with(client, tmp_path)

        assert caught.value.halt_kind == "unclassified"
        assert SECRET not in str(caught.value)
        assert SECRET not in caught.value.subtype

    @pytest.mark.parametrize("stage", STAGES)
    def test_the_client_is_disconnected_and_the_scratch_directory_removed(
        self, tmp_path: Path, stage: Stage
    ) -> None:
        client = _Boundary(stage, _process_error())

        with pytest.raises(TurnFailed):
            _converse_with(client, tmp_path)

        assert client.disconnected
        assert list((tmp_path / "cfg").iterdir()) == []

    @pytest.mark.parametrize("stage", ["query", "receive", "mid_stream"])
    def test_a_failed_turn_is_audited_without_content(self, tmp_path: Path, stage: Stage) -> None:
        with pytest.raises(TurnFailed):
            _converse_with(_Boundary(stage, _process_error()), tmp_path)

        (record,) = _audit_lines(tmp_path)
        assert record["outcome"] == "failed"
        assert record["experiment_id"] == "exp-001"
        assert SECRET not in json.dumps(record)

    def test_a_connect_failure_sends_no_turn_so_nothing_is_audited(self, tmp_path: Path) -> None:
        with pytest.raises(TurnFailed):
            _converse_with(_Boundary("connect", _process_error()), tmp_path)

        assert _audit_lines(tmp_path) == []


class TestOtherFailuresKeepTheirType:
    """R1, R2: only SDK failures that produced no result are reclassified."""

    @pytest.mark.parametrize("stage", ["query", "receive"])
    def test_an_application_defect_is_not_turned_into_an_sdk_outcome(
        self, tmp_path: Path, stage: Stage
    ) -> None:
        with pytest.raises(RuntimeError, match="application defect"):
            _converse_with(_Boundary(stage, RuntimeError("application defect")), tmp_path)

    def test_a_cancellation_is_not_turned_into_a_halt(self, tmp_path: Path) -> None:
        with pytest.raises(asyncio.CancelledError):
            _converse_with(_Boundary("query", asyncio.CancelledError()), tmp_path)

    def test_a_typed_failure_keeps_its_kind(self, tmp_path: Path) -> None:
        failure = TurnFailed("error_during_execution", False, "interrupted_stream")

        with pytest.raises(TurnFailed) as caught:
            _converse_with(_Boundary("query", failure), tmp_path)

        assert caught.value is failure
        assert caught.value.halt_kind == "interrupted_stream"


class TestCleanupDoesNotMaskWhatWasInFlight:
    """R2: a disconnect that fails while a cancellation or a typed failure is propagating must not
    replace it."""

    def test_a_cancellation_survives_a_failed_disconnect(self, tmp_path: Path) -> None:
        client = _Boundary(None, None, disconnect_error=_process_error())

        with pytest.raises(asyncio.CancelledError):
            _converse_with(client, tmp_path, body=asyncio.CancelledError())

        assert client.disconnected

    def test_a_typed_halt_survives_a_failed_disconnect(self, tmp_path: Path) -> None:
        client = _Boundary(None, None, disconnect_error=_connection_error())
        failure = TurnFailed("error_during_execution", False, "interrupted_stream")

        with pytest.raises(TurnFailed) as caught:
            _converse_with(client, tmp_path, body=failure)

        assert caught.value is failure

    def test_a_malformed_reply_failure_survives_a_failed_disconnect(self, tmp_path: Path) -> None:
        client = _Boundary(None, None, disconnect_error=_process_error())
        failure = TurnFailed("structured_output_invalid", False)

        with pytest.raises(TurnFailed) as caught:
            _converse_with(client, tmp_path, body=failure)

        assert caught.value is failure
        assert caught.value.halt_kind is None

    def test_a_deadline_survives_a_failed_disconnect(self, tmp_path: Path) -> None:
        client = _Boundary(None, None, disconnect_error=_process_error())
        failure = TurnFailed("deadline_exceeded", False, "deadline_exceeded")

        with pytest.raises(TurnFailed) as caught:
            _converse_with(client, tmp_path, body=failure)

        assert caught.value.halt_kind == "deadline_exceeded"

    def test_an_sdk_failure_survives_a_failed_disconnect_as_the_halt(self, tmp_path: Path) -> None:
        client = _Boundary("query", _process_error(), disconnect_error=_connection_error())

        with pytest.raises(TurnFailed) as caught:
            _converse_with(client, tmp_path)

        assert caught.value.halt_kind == "unclassified"
        assert SECRET not in str(caught.value)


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


class _Recorder:
    def __init__(self) -> None:
        self.events: list[IterationCommitted] = []

    def on_iteration_committed(self, event: IterationCommitted) -> None:
        self.events.append(event)


@dataclass
class Ending:
    plugin: Plugin
    run: ScriptedRun
    result: RunResult | None
    escaped: Exception | None
    observer: _Recorder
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
    observer = _Recorder()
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
            result = optimize_api(plugin, RUN, [observer])
        except Exception as exc:
            escaped = exc
    elapsed = time.monotonic() - started
    return Ending(
        plugin, run, result, escaped, observer, elapsed, head, _children_gone(before), config,
        stage, fail_on,
    )


def _nothing_left_behind(ending: Ending) -> None:
    plugin = ending.plugin
    assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
    assert list((plugin.repo / ".clo-worktrees").glob("*")) == []
    assert get_head_sha(cwd=plugin.repo) == ending.head
    assert list(ending.config_dir.iterdir()) == []
    assert ending.children_left == set()


SCENARIOS = [
    pytest.param(("connect", _process_error, 1), id="startup_connect_process_error"),
    pytest.param(("connect", _not_found, 1), id="startup_cli_not_found"),
    pytest.param(("query", _process_error, 2), id="second_experiment_query_process_error"),
    pytest.param(("receive", _connection_error, 2), id="second_experiment_receive_connection_error"),
    pytest.param(("mid_stream", _process_error, 2), id="second_experiment_mid_stream_process_error"),
    pytest.param(("mid_stream", _decode_error, 1), id="first_experiment_mid_stream_decode_error"),
]


class TestARunWhoseConversationFailsHalts:
    """R1, R3: the run ends with a typed ``unclassified`` halt, the experiments committed before it
    stay, and the failed one consumes neither an experiment id nor an abandoned slot."""

    @pytest.fixture(scope="class", params=SCENARIOS)
    def ending(self, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Ending:
        stage, fault, fail_on = request.param
        return _play(tmp_path_factory.mktemp("sdk-fault"), stage, fault, fail_on)

    def test_the_run_halts_as_unclassified_without_the_exception_text(self, ending: Ending) -> None:
        result = ending.finished()

        assert result.status is RunStatus.aborted
        assert result.completion_reason is CompletionReason.halted
        assert isinstance(result.halt, ConversationHalt)
        assert result.halt.halt_kind == "unclassified"
        assert SECRET not in result.model_dump_json()

    def test_earlier_experiments_stay_and_the_failed_one_records_nothing(
        self, ending: Ending
    ) -> None:
        committed = ending.fail_on - 1

        records = get_experiment_log(experiment_branch(RUN), cwd=ending.plugin.repo)

        assert [(r.experiment_id, r.outcome) for r in records] == [
            (f"exp-00{n}", "success") for n in range(1, committed + 1)
        ]
        assert ending.finished().total_experiments == committed
        assert len(ending.observer.events) == committed

    def test_no_abandoned_slot_is_consumed(self, ending: Ending) -> None:
        records = get_experiment_log(experiment_branch(RUN), cwd=ending.plugin.repo)

        assert [r for r in records if r.outcome == "abandoned"] == []
        assert "max_abandoned_iterations" not in ending.finished().stop_reason

    def test_it_ends_at_once_and_leaves_nothing_behind(self, ending: Ending) -> None:
        assert ending.elapsed < PATIENCE * ending.fail_on
        _nothing_left_behind(ending)

    def test_the_failed_turn_is_audited_without_content(self, ending: Ending) -> None:
        audit = ending.plugin.repo / "clo" / "output" / RUN / "audit.jsonl"
        text = audit.read_text() if audit.exists() else ""
        lines = [json.loads(line) for line in text.splitlines()]
        failing = f"exp-00{ending.fail_on}"

        outcomes = [r["outcome"] for r in lines if r["experiment_id"] == failing]

        assert SECRET not in text
        assert outcomes == ([] if ending.stage == "connect" else ["failed"])


class TestAHaltedRunContinuesWithTheSameSlot:
    """R3: continuing the run after the failure commits the experiment the halt did not consume."""

    def test_the_continued_run_commits_the_next_experiment(self, tmp_path: Path) -> None:
        ending = _play(tmp_path, "query", _process_error, 1)
        assert isinstance(ending.finished().halt, ConversationHalt)

        script = {"exp-001": [steps(7)], "exp-002": [steps(5)]}
        with scripted_run(ending.plugin, script, watchdog_seconds=WATCHDOG):
            result = optimize_api(ending.plugin, RUN)

        records = get_experiment_log(experiment_branch(RUN), cwd=ending.plugin.repo)
        assert result.status is RunStatus.completed
        assert [(r.experiment_id, r.outcome) for r in records][:1] == [("exp-001", "success")]


class TestTheCommandMapsAnSdkFailure:
    """R1: ``clo optimize`` exits 2 with ``conversation_halt`` and ``details.halt_kind``, and shows
    neither the exception text nor a traceback."""

    @pytest.fixture(scope="class", params=["json", "text"])
    def done(
        self, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
    ) -> tuple[str, Result]:
        plugin = seed_plugin(tmp_path_factory.mktemp("cli") / "p", max_iterations=1)
        with (
            scripted_run(plugin, {"exp-001": [steps(7)]}, watchdog_seconds=WATCHDOG),
            _faulty(1, "query", _process_error),
        ):
            result = optimize_cli(plugin, "--run-id", RUN, "--output", request.param)
        return request.param, result

    def test_the_exit_status_is_two(self, done: tuple[str, Result]) -> None:
        assert done[1].exit_code == 2  # noqa: PLR2004

    def test_the_error_names_the_code_and_the_halt_kind(self, done: tuple[str, Result]) -> None:
        output, result = done

        if output == "text":
            assert "Error: conversation_halt:" in result.stderr
            assert "unclassified" in result.stderr
            return
        errors = [
            json.loads(line)
            for line in result.stderr.splitlines()
            if line.startswith("{") and '"code"' in line
        ]
        assert [e["code"] for e in errors] == ["conversation_halt"]
        assert errors[0]["details"] == {"halt_kind": "unclassified"}

    def test_neither_the_exception_text_nor_a_traceback_is_shown(
        self, done: tuple[str, Result]
    ) -> None:
        result = done[1]
        shown = result.stdout + result.stderr

        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert SECRET not in shown
        assert "Traceback" not in shown
