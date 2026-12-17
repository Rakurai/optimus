"""Bounds and exits of the conversation loop (slice: bounds and exits; R1 to R6, R9).

Every ending of an iteration that is not a commit runs the real loop and the real Claude Agent SDK
CLI against the loopback stub gateway of ``tests/scripted_run.py`` (synthetic credentials, egress
trap). Failures are injected at the gateway (``tests.stub_gateway.Fault``) or by the model's own
behavior. Each class plays one scenario per parameter and its tests read what that run left: the
run result, the record on the run branch, the observers' events, the worktrees, the caller's HEAD,
the scratch directory and the processes the run started.

Exits table of the spec: a halt (an API failure, a deadline, an interrupted stream) ends the run
with exit 2 and consumes no slot; a missing or malformed structured reply abandons the iteration
and consumes one; an application cancel is an interrupt that records nothing. Observers hear only
about a committed or abandoned iteration, so a halt and a cancel deliver nothing.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.git_ops import get_experiment_log, get_head_sha
from clo.core.run_loop import ConversationHalt, RunResult
from clo.messages import IterationCommitted
from clo.models.experiment import CompletionReason, RunStatus
from tests.git_record_support import (
    Plugin,
    experiment_branch,
    interrupt,
    seed_plugin,
    steps,
    worktree_paths,
)
from tests.scripted_run import (
    ScriptedRun,
    child_pids,
    configure_optimizer,
    optimize_api,
    optimize_cli,
    scripted_run,
)
from tests.stub_gateway import Fault

RUN = "run-exit"
WATCHDOG = 60
PATIENCE = 20
"""Seconds an ending that needs no retry or deadline may take."""

FAILED_CALL = Fault(kind="status", status=400)
STALLED_CALL = Fault(kind="stall", seconds=120)


class Recorder:
    """An iteration observer that keeps what it was told."""

    def __init__(self) -> None:
        self.events: list[IterationCommitted] = []

    def on_iteration_committed(self, event: IterationCommitted) -> None:
        self.events.append(event)


@dataclass(frozen=True)
class Scenario:
    """One way an iteration can end badly. ``expect`` is the halt kind or the abandon reason."""

    name: str
    expect: str
    optimizer: tuple[str, ...] = ()
    fault: Fault | None = None
    plain_text: bool = False
    invalid_kinds: frozenset[str] = frozenset()
    never_structured: bool = False
    hypotheses: tuple[str, ...] = ()
    lessons: tuple[str, ...] = ()
    watchdog: float = WATCHDOG
    patience: float = PATIENCE


@dataclass
class Ending:
    plugin: Plugin
    run: ScriptedRun
    result: RunResult | None
    observer: Recorder
    elapsed: float
    head: str
    children_left: set[str]
    config_dir: Path
    scenario: Scenario

    def finished(self) -> RunResult:
        assert self.result is not None, "the run was still going when the watchdog interrupted it"
        return self.result


def _children_gone(before: set[str]) -> set[str]:
    deadline = time.monotonic() + 5
    left = child_pids() - before
    while left and time.monotonic() < deadline:
        time.sleep(0.2)
        left = child_pids() - before
    return left


def _play(root: Path, scenario: Scenario, *, iterations: int = 2) -> Ending:
    plugin = seed_plugin(root / "p", max_iterations=iterations, max_abandoned=1)
    config = root / "cfg"
    configure_optimizer(plugin, f"config_dir: {config}", *scenario.optimizer)
    head = get_head_sha(cwd=plugin.repo)
    before = child_pids()
    observer = Recorder()
    started = time.monotonic()
    with scripted_run(
        plugin,
        {"exp-001": [steps(7)], "exp-002": [steps(5)]},
        hypotheses={"exp-001": list(scenario.hypotheses)} if scenario.hypotheses else None,
        lessons={"exp-001": scenario.lessons[0]} if scenario.lessons else None,
        never_structured=scenario.never_structured,
        plain_text=scenario.plain_text,
        invalid_kinds=scenario.invalid_kinds,
        fault=scenario.fault,
        watchdog_seconds=scenario.watchdog,
    ) as run:
        try:
            result: RunResult | None = optimize_api(plugin, RUN, [observer])
        except KeyboardInterrupt:
            result = None
    elapsed = time.monotonic() - started
    return Ending(
        plugin, run, result, observer, elapsed, head, _children_gone(before), config, scenario
    )


def _nothing_left_behind(ending: Ending) -> None:
    plugin = ending.plugin
    assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
    assert list((plugin.repo / ".clo-worktrees").glob("*")) == []
    assert get_head_sha(cwd=plugin.repo) == ending.head
    assert list(ending.config_dir.iterdir()) == []
    assert ending.children_left == set()


ABANDONS = [
    Scenario(
        "turn_limit_without_a_proposal",
        "proposer_malformed",
        optimizer=("turn_max_turns: 2",),
        never_structured=True,
    ),
    Scenario("empty_hypothesis", "proposer_malformed", hypotheses=("",)),
    Scenario("empty_lesson", "lesson_malformed", lessons=("",)),
    Scenario(
        "invalid_proposal_until_the_retry_limit",
        "proposer_malformed",
        invalid_kinds=frozenset({"opening"}),
    ),
    Scenario(
        "invalid_lesson_until_the_retry_limit",
        "lesson_malformed",
        invalid_kinds=frozenset({"evaluation"}),
    ),
]

DEADLINE = ("turn_deadline_seconds: 2",)
HALTS = [
    Scenario(
        "failing_gateway",
        "deadline_exceeded",
        optimizer=DEADLINE,
        fault=FAILED_CALL,
        watchdog=30,
        patience=15,
    ),
    Scenario(
        "stalled_call",
        "deadline_exceeded",
        optimizer=DEADLINE,
        fault=STALLED_CALL,
        watchdog=30,
        patience=15,
    ),
]


class TestAMissingOrMalformedReplyAbandonsTheIteration:
    """R2 row 2, R4, R6: the iteration is recorded as abandoned, the slot is consumed, observers
    hear of the abandon, and nothing is left behind."""

    @pytest.fixture(scope="class", params=ABANDONS, ids=lambda s: s.name)
    def ending(self, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Ending:
        return _play(tmp_path_factory.mktemp("abandon"), request.param)

    def test_the_record_is_an_abandon_with_the_malformed_reason(self, ending: Ending) -> None:
        result = ending.finished()

        (record,) = get_experiment_log(experiment_branch(RUN), cwd=ending.plugin.repo)

        assert result.halt is None
        assert (record.outcome, record.abandon_reason) == ("abandoned", ending.scenario.expect)

    def test_the_abandoned_slot_is_consumed(self, ending: Ending) -> None:
        result = ending.finished()

        assert result.status is RunStatus.completed
        assert result.completion_reason is CompletionReason.budget_exhausted
        assert "max_abandoned_iterations" in result.stop_reason
        assert result.total_experiments == 0

    def test_observers_receive_the_abandon_once(self, ending: Ending) -> None:
        ending.finished()

        (event,) = ending.observer.events

        assert event.record.abandon_reason == ending.scenario.expect

    def test_nothing_is_left_behind(self, ending: Ending) -> None:
        ending.finished()

        _nothing_left_behind(ending)


class TestAnEndingThatIsAHaltStopsTheRunAndConsumesNoSlot:
    """R1, R2 row 1, R4: with a structured-output schema the CLI re-prompts after a failed call
    (a 400 answers thousands of requests in seconds; a 401 retries and then goes on) and never
    returns the failure, so only the deadline ends such a turn. The classification of the failure
    results themselves is covered at the SDK boundary in ``test_conversation_robustness.py``."""

    @pytest.fixture(scope="class", params=HALTS, ids=lambda s: s.name)
    def ending(self, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Ending:
        return _play(tmp_path_factory.mktemp("halt"), request.param)

    def test_the_run_halts_with_the_kind_of_the_ending(self, ending: Ending) -> None:
        result = ending.finished()

        assert result.status is RunStatus.aborted
        assert result.completion_reason is CompletionReason.halted
        assert isinstance(result.halt, ConversationHalt)
        assert result.halt.halt_kind == ending.scenario.expect

    def test_nothing_is_recorded_and_no_slot_is_consumed(self, ending: Ending) -> None:
        result = ending.finished()

        assert result.total_experiments == 0
        assert get_experiment_log(experiment_branch(RUN), cwd=ending.plugin.repo) == []
        assert ending.observer.events == []

    def test_it_ends_within_the_bound_and_leaves_nothing_behind(self, ending: Ending) -> None:
        ending.finished()

        assert ending.elapsed < ending.scenario.patience
        _nothing_left_behind(ending)


class TestAModelThatOnlyAnswersInText:
    """R1, AC 7: a model that never calls the structured-output tool is re-prompted by the CLI
    without pause; the turn limit does not bound it, the deadline does."""

    @pytest.fixture(scope="class")
    def ending(self, tmp_path_factory: pytest.TempPathFactory) -> Ending:
        scenario = Scenario(
            "plain_text",
            "deadline_exceeded",
            optimizer=("turn_deadline_seconds: 3", "turn_max_turns: 100000"),
            plain_text=True,
            watchdog=30,
            patience=15,
        )
        return _play(tmp_path_factory.mktemp("plain"), scenario)

    def test_the_deadline_halts_the_run_and_the_stub_counted_the_requests(
        self, ending: Ending
    ) -> None:
        result = ending.finished()

        assert isinstance(result.halt, ConversationHalt)
        assert result.halt.halt_kind == "deadline_exceeded"
        assert ending.run.requests > 1
        assert ending.elapsed < ending.scenario.patience

    def test_the_child_process_and_the_worktree_are_gone(self, ending: Ending) -> None:
        ending.finished()

        _nothing_left_behind(ending)


class TestAHaltedRunContinuesWithTheSameSlot:
    """R6: a halt leaves the chain's slot unconsumed, so continuing the run gives the interrupted
    experiment's id and a committed experiment."""

    def test_the_continued_run_commits_the_experiment_the_halt_did_not_consume(
        self, tmp_path: Path
    ) -> None:
        ending = _play(tmp_path, HALTS[0], iterations=1)
        assert isinstance(ending.finished().halt, ConversationHalt)

        with scripted_run(ending.plugin, {"exp-001": [steps(7)]}, watchdog_seconds=WATCHDOG):
            result = optimize_api(ending.plugin, RUN)

        records = get_experiment_log(experiment_branch(RUN), cwd=ending.plugin.repo)
        assert result.status is RunStatus.completed
        assert [(r.experiment_id, r.outcome) for r in records] == [("exp-001", "success")]


class TestAnApplicationCancel:
    """R2 row 5, R4, R9: an interrupt records nothing, consumes no slot, notifies no observer and
    leaves no child process, worktree or scratch directory."""

    def test_nothing_is_recorded_nothing_is_left_and_the_slot_is_free(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
        config = tmp_path / "cfg"
        configure_optimizer(plugin, f"config_dir: {config}")
        head = get_head_sha(cwd=plugin.repo)
        before = child_pids()
        observer = Recorder()

        with scripted_run(plugin, {"exp-001": [interrupt]}, watchdog_seconds=WATCHDOG):
            with pytest.raises(KeyboardInterrupt):
                optimize_api(plugin, RUN, [observer])

        assert get_experiment_log(experiment_branch(RUN), cwd=plugin.repo) == []
        assert observer.events == []
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert get_head_sha(cwd=plugin.repo) == head
        assert list(config.iterdir()) == []
        assert _children_gone(before) == set()
        with scripted_run(plugin, {"exp-001": [steps(7)]}, watchdog_seconds=WATCHDOG):
            result = optimize_api(plugin, RUN)
        assert [r.experiment_id for r in result.experiments] == ["exp-001"]


class TestTheCommandMapsAHalt:
    """R5: ``clo optimize`` exits 2 with the code ``conversation_halt`` and the halt kind."""

    @pytest.fixture(scope="class", params=["json", "text"])
    def done(
        self, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
    ) -> tuple[str, Result]:
        plugin = seed_plugin(tmp_path_factory.mktemp("cli") / "p", max_iterations=1)
        configure_optimizer(plugin, *DEADLINE)
        with scripted_run(plugin, {"exp-001": [steps(7)]}, fault=FAILED_CALL, watchdog_seconds=30):
            result = optimize_cli(plugin, "--run-id", RUN, "--output", request.param)
        return request.param, result

    def test_the_exit_status_is_two(self, done: tuple[str, Result]) -> None:
        assert done[1].exit_code == 2  # noqa: PLR2004

    def test_the_error_names_the_code_and_the_halt_kind(self, done: tuple[str, Result]) -> None:
        output, result = done

        if output == "text":
            assert "conversation_halt" in result.stderr
            assert "deadline_exceeded" in result.stderr
            return
        errors = [
            json.loads(line)
            for line in result.stderr.splitlines()
            if line.startswith("{") and '"code"' in line
        ]
        assert [e["code"] for e in errors] == ["conversation_halt"]
        assert errors[0]["details"] == {"halt_kind": "deadline_exceeded"}


class TestAnUnscriptedExperimentFailsFast:
    """R8: the cap-0 abandon test of ``test_conversation_scope.py`` scripts only ``exp-001`` while
    the policy allows five abandons, so the loop starts ``exp-002``, the stub's script raised, the
    connection dropped and the CLI retried for about three minutes before the run halted. A script
    error now interrupts the run at once (the CLI would otherwise re-prompt a failing call
    without end) and shows in ``gateway.errors``."""

    def test_a_script_error_ends_the_run_at_once_and_is_visible(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        started = time.monotonic()

        with scripted_run(plugin, {"exp-001": [steps(7)]}, watchdog_seconds=WATCHDOG) as run:
            with pytest.raises(KeyboardInterrupt):
                optimize_api(plugin, RUN)

        assert time.monotonic() - started < PATIENCE
        assert set(run.gateway.errors) == {"KeyError: 'exp-002'"}
