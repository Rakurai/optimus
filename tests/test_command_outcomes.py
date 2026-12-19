"""What ``clo optimize`` tells a reader about how a run ended.

Each command outcome is produced by the real command on the scripted offline conversation and read
in both output formats. A reader must be able to tell the outcomes below apart from the status, the
code and the exit status.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.git_ops import get_experiment_log
from tests.fixtures.measuring_adapter import FAILS, RUN_RAISES
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    Plugin,
    branch_commits,
    experiment_branch,
    git,
    run_optimization,
    seed_plugin,
    steps,
    write,
)
from tests.platform_support import seed_recording_plugin
from tests.scripted_run import configure_optimizer, optimize_cli, scripted_run, stderr_error
from tests.stub_gateway import Fault

ADAPTER = "tests.fixtures.measuring_adapter:MeasuringAdapter"
RUN = "run-outcome"
FORMATS = ["json", "text"]
"""Both renderings of every outcome."""


def _typed_adapter_plugin(tmp_path: Path, secrets: tuple[str, ...] = ()) -> Plugin:
    plugin, _ = seed_recording_plugin(tmp_path, secrets=secrets)
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = ADAPTER
    manifest_path.write_text(json.dumps(manifest))
    add_and_commit("typed adapter", cwd=plugin.repo)
    return plugin


def _stopped(done: Result, fmt: str) -> dict[str, object]:
    """The branch, status and reasons of a command that exited 0, from stdout in either format."""
    assert done.exit_code == 0, done.stderr
    if fmt == "json":
        shown = json.loads(done.stdout)
    else:
        shown = dict(line.split(": ", 1) for line in done.stdout.splitlines() if ": " in line)
    return {k: shown.get(k) for k in ("branch", "status", "completion_reason", "stop_reason")}


def _failed(done: Result, fmt: str, exit_code: int) -> tuple[str, str]:
    """The ``(code, message)`` of a command that exited non-zero, from stderr in either format."""
    assert done.exit_code == exit_code, done.stdout + done.stderr
    assert done.stdout == ""
    if fmt == "json":
        error = stderr_error(done)
        return str(error["code"]), str(error["message"])
    (line,) = [ln for ln in done.stderr.splitlines() if ln.startswith("Error: ")]
    code, _, message = line.removeprefix("Error: ").partition(": ")
    return (code, message) if message else ("", code)


@pytest.mark.parametrize("fmt", FORMATS)
class TestACompletedRunSaysSo:
    def test_a_restarted_experiment_reads_its_earlier_tries_and_stops_at_once(
        self, tmp_path: Path, fmt: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, RUN, {"exp-001": [steps(7)]})
        before = branch_commits(plugin, experiment_branch(RUN))

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        assert _stopped(done, fmt) == {
            "branch": experiment_branch(RUN),
            "status": "completed",
            "completion_reason": "budget_exhausted",
            "stop_reason": "max_iterations reached (1)",
        }
        assert branch_commits(plugin, experiment_branch(RUN)) == before

    def test_a_committed_change_says_changed(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(
                plugin, "--run-id", RUN, "--instruction", "Fewer steps", "--output", fmt
            )

        shown = _stopped(done, fmt)
        assert (shown["status"], shown["completion_reason"]) == ("completed", "changed")
        assert shown["stop_reason"] == "change committed"
        (record,) = get_experiment_log(experiment_branch(RUN), cwd=plugin.repo)
        assert record.primary_after is not None


@pytest.mark.parametrize("fmt", FORMATS)
class TestARefusalOrAFailedChangeIsExitOne:
    def test_a_change_that_cannot_be_made_is_change_abandoned_with_no_commit(
        self, tmp_path: Path, fmt: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        stray = {"exp-001": [write("plugin/stray.txt", "outside the surface\n")]}
        tip = git("rev-parse", "main", cwd=plugin.repo)

        with scripted_run(plugin, stray):
            done = optimize_cli(plugin, "--branch", "main", "--instruction", "x", "--output", fmt)

        code, _ = _failed(done, fmt, 1)
        assert code == "change_abandoned"
        assert git("rev-parse", "main", cwd=plugin.repo) == tip

    def test_an_unset_required_value_is_missing_inputs(self, tmp_path: Path, fmt: str) -> None:
        plugin = _typed_adapter_plugin(tmp_path, secrets=("UNSET_PLUGIN_SECRET",))

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--branch", "main", "--instruction", "x", "--output", fmt)

        code, _ = _failed(done, fmt, 1)
        assert code == "missing_inputs"

    def test_a_branch_that_does_not_exist_is_refused(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p")

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--branch", "nope", "--output", fmt)

        code, message = _failed(done, fmt, 1)
        assert code == "BRANCH_NOT_FOUND" if fmt == "json" else "nope" in message + code


@pytest.mark.parametrize("fmt", FORMATS)
class TestAHaltIsExitTwoWithItsType:
    """A halt names its category in ``code`` and leaves no commit for a try with no output."""

    def test_a_conversation_halt(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
        configure_optimizer(plugin, "turn_deadline_seconds: 2")

        with scripted_run(
            plugin, {"exp-001": [steps(7)]}, fault=Fault(kind="status", status=400), watchdog_seconds=30
        ):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        code, message = _failed(done, fmt, 2)
        assert code == "conversation_halt"
        assert "deadline_exceeded" in message
        assert get_experiment_log(experiment_branch(RUN), cwd=plugin.repo) == []

    def test_a_runner_that_raises_is_an_infrastructure_halt_with_no_commit(
        self, tmp_path: Path, fmt: str
    ) -> None:
        plugin = _typed_adapter_plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(RUN_RAISES)]}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        code, _ = _failed(done, fmt, 2)
        assert code == "infrastructure_halt"
        assert get_experiment_log(experiment_branch(RUN), cwd=plugin.repo) == []

    def test_a_broken_evaluator_commits_the_try_unscored_and_then_halts(
        self, tmp_path: Path, fmt: str
    ) -> None:
        plugin = _typed_adapter_plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(FAILS)]}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        code, _ = _failed(done, fmt, 2)
        assert code == "infrastructure_halt"
        (record,) = get_experiment_log(experiment_branch(RUN), cwd=plugin.repo)
        assert (record.outcome, record.primary_after, record.lesson) == ("unscored", None, "")
        assert record.output_subpath.endswith("/attempt-001")
        assert (plugin.repo / "clo" / "output" / record.output_subpath).is_dir()
