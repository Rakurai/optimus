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

from tests.git_record_support import (
    branch_commits,
    experiment_branch,
    run_optimization,
    seed_plugin,
    steps,
)
from tests.scripted_run import optimize_cli, scripted_run, stderr_error

ADAPTER = "tests.fixtures.measuring_adapter:MeasuringAdapter"
RUN = "run-outcome"
FORMATS = ["json", "text"]
"""Both renderings of every outcome."""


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


@pytest.mark.parametrize("fmt", FORMATS)
class TestARefusalOrAFailedChangeIsExitOne:


    def test_a_branch_that_does_not_exist_is_refused(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p")

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--branch", "nope", "--output", fmt)

        code, message = _failed(done, fmt, 1)
        assert code == "BRANCH_NOT_FOUND" if fmt == "json" else "nope" in message + code


