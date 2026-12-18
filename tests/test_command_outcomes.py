"""What ``clo optimize`` tells a reader about how a run ended (#130; R1).

Each command outcome is produced by the real command on the scripted offline conversation and read
in both output formats. Refusal (exit 1) and operator interrupt (exit 130) are protected where
they arise, in ``test_run_start_dirty_surface.py`` and ``test_interrupted_run.py``; an agent stop
and an abandoned marker as a record are in ``test_conversation_loop.py`` and
``test_abandon_diagnostic.py``. A reader must be able to tell the outcomes below apart from the
status and the code, never from the exit status alone.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.git_ops import get_experiment_log
from tests.fixtures.measuring_adapter import BOOL_PRIMARY, FAILS
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    Plugin,
    branch_commits,
    experiment_branch,
    legacy_branch,
    run_optimization,
    seed_plugin,
    steps,
)
from tests.platform_support import seed_recording_plugin
from tests.run_start_support import optimize_cli as optimize_scripted
from tests.run_start_support import run_branches, stderr_error
from tests.scripted_run import configure_optimizer, optimize_cli, scripted_run
from tests.stub_gateway import Fault

ADAPTER = "tests.fixtures.measuring_adapter:MeasuringAdapter"
RUN = "run-outcome"
FORMATS = ["json", "text"]
"""Both renderings of every outcome."""


def _typed_adapter_plugin(tmp_path: Path, baseline_steps: int) -> Plugin:
    plugin, _ = seed_recording_plugin(tmp_path, baseline_steps=baseline_steps, secrets=())
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = ADAPTER
    manifest_path.write_text(json.dumps(manifest))
    add_and_commit("typed adapter", cwd=plugin.repo)
    return plugin


def _stopped(done: Result, fmt: str) -> dict[str, object]:
    """The run id, status and reasons of a command that exited 0, from stdout in either format."""
    assert done.exit_code == 0, done.stderr
    if fmt == "json":
        shown = json.loads(done.stdout)
    else:
        shown = dict(line.split(": ", 1) for line in done.stdout.splitlines() if ": " in line)
    return {k: shown.get(k) for k in ("run_id", "status", "completion_reason", "stop_reason")}


def _halted(done: Result, fmt: str) -> tuple[str, str]:
    """The ``(code, message)`` of a command that exited 2, from stderr in either format."""
    assert done.exit_code == 2, done.stdout + done.stderr  # noqa: PLR2004
    assert done.stdout == ""
    if fmt == "json":
        error = stderr_error(done)
        return str(error["code"]), str(error["message"])
    (line,) = [ln for ln in done.stderr.splitlines() if ln.startswith("Error: ")]
    code, _, message = line.removeprefix("Error: ").partition(": ")
    return code, message


def _continues_the_run(message: str) -> bool:
    return f"clo optimize --run-id {RUN}" in message


@pytest.mark.parametrize("fmt", FORMATS)
class TestACompletedRunSaysSo:
    def test_a_stop_condition_is_a_completed_status_with_its_reason(
        self, tmp_path: Path, fmt: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, RUN, {"exp-001": [steps(7)]})

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        assert _stopped(done, fmt) == {
            "run_id": RUN,
            "status": "completed",
            "completion_reason": "budget_exhausted",
            "stop_reason": "max_iterations reached (1)",
        }


@pytest.mark.parametrize("fmt", FORMATS)
class TestARunThatStoppedShortIsAbortedWithATypedReason:
    """The command exits 0, so the status and a reason that is not prose are the only signal."""

    def test_a_baseline_without_a_usable_metric(self, tmp_path: Path, fmt: str) -> None:
        plugin = _typed_adapter_plugin(tmp_path, BOOL_PRIMARY)

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        shown = _stopped(done, fmt)
        assert (shown["status"], shown["completion_reason"]) == ("aborted", "baseline_unusable")
        assert run_branches(plugin) == []

    def test_a_run_branch_that_cannot_be_continued(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        branch = legacy_branch(plugin, RUN, "0.6")
        before = branch_commits(plugin, branch)

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        shown = _stopped(done, fmt)
        assert (shown["status"], shown["completion_reason"]) == ("aborted", "run_not_continuable")
        assert branch_commits(plugin, branch) == before


@pytest.mark.parametrize("fmt", FORMATS)
class TestAHaltIsExitTwoWithItsTypeAndHowToContinue:
    """A halt names its category in ``code``, names the run and how to continue it, and leaves no
    experiment, measured or abandoned, for the one in flight."""

    def test_a_conversation_halt(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
        configure_optimizer(plugin, "turn_deadline_seconds: 2")

        with scripted_run(
            plugin, {"exp-001": [steps(7)]}, fault=Fault(kind="status", status=400), watchdog_seconds=30
        ):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        code, message = _halted(done, fmt)
        assert code == "conversation_halt"
        assert "deadline_exceeded" in message
        assert _continues_the_run(message)
        assert get_experiment_log(experiment_branch(RUN), cwd=plugin.repo) == []

    def test_an_integrity_halt(self, tmp_path: Path, fmt: str) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)

        done = optimize_scripted(
            plugin, {"exp-001": [steps(7)]}, "--run-id", RUN, "--output", fmt,
            after_evaluation=steps(3),
        )

        code, message = _halted(done, fmt)
        assert code == "integrity_halt"
        assert _continues_the_run(message)
        assert get_experiment_log(experiment_branch(RUN), cwd=plugin.repo) == []

    def test_an_infrastructure_halt(self, tmp_path: Path, fmt: str) -> None:
        plugin = _typed_adapter_plugin(tmp_path, FAILS)

        with scripted_run(plugin, {}):
            done = optimize_cli(plugin, "--run-id", RUN, "--output", fmt)

        code, message = _halted(done, fmt)
        assert code == "infrastructure_halt"
        assert _continues_the_run(message)
        assert run_branches(plugin) == []
