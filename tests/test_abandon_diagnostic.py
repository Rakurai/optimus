"""Behavior of the abandoned marker's diagnostic (slice: abandoned iterations leave a diagnostic).

Each scenario is produced by the real ``optimize`` and read back from a fresh clone through
``clo show`` and ``clo history`` and from Git directly. Expected scores come from the evaluator
formula in ``tests/git_record_support.py``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from clo.adapters.base_adapter import RUNNER_STREAM_TRACE_LIMIT
from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from tests.git_record_support import (
    Edit,
    Plugin,
    both,
    experiment_branch,
    git,
    run_optimization,
    seed_plugin,
    steps,
    write,
)
from tests.scripted_run import SYNTHETIC_KEY, optimize_api, scripted_run

runner = CliRunner()

REJECTED = "SENTINEL_REJECTED_EDIT"
RUNNER_FAILURE = "SENTINEL_RUNNER_FAILURE"
CAUSE_LIMIT = RUNNER_STREAM_TRACE_LIMIT

REJECTED_FILES = both(
    write("surfaces/broken.yaml", f"key: [{REJECTED}\n"),
    write("plugin/stray.txt", f"{REJECTED}\n"),
)


@dataclass
class Scenario:
    reason: str
    stage: str
    script: dict[str, list[Edit]]


SCENARIOS = {
    "check": Scenario(
        "check_burnout", "check", {"exp-001": [both(steps(5), REJECTED_FILES)]}
    ),
    "repair": Scenario(
        "repair_burnout",
        "repair",
        {"exp-001": [write("surfaces/sampler.yaml", f"steps: {RUNNER_FAILURE}\n")]},
    ),
}


def _run(tmp_path: Path, scenario: Scenario) -> tuple[Plugin, str]:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
    run_optimization(plugin, "run-abandon", scenario.script)
    return plugin, experiment_branch("run-abandon")


def _cli(clone: Path, *args: str) -> Result:
    result = runner.invoke(app, [*args, "--plugin-dir", str(clone)])
    assert result.exit_code == 0, result.output
    return result


def _clone(plugin: Plugin, scratch: Path) -> Path:
    """A real ``file://`` clone: its cards are read from Git alone."""
    scratch.mkdir(parents=True, exist_ok=True)
    clone = scratch / "fresh-clone"
    git("clone", "--quiet", f"file://{plugin.repo}", str(clone), cwd=scratch)
    return clone


@pytest.mark.parametrize("name", SCENARIOS)
class TestAnAbandonedMarkerNamesWhatStopped:
    """R1: experiment, stage, reason and the idea, from the marker alone."""

    def test_show_json_from_a_fresh_clone(self, tmp_path: Path, name: str) -> None:
        scenario = SCENARIOS[name]
        plugin, branch = _run(tmp_path, scenario)
        (marker,) = get_experiment_log(branch, cwd=plugin.repo)
        clone = _clone(plugin, tmp_path / "scratch")

        shown = json.loads(_cli(clone, "show", marker.commit_sha, "--output", "json").output)

        assert shown["experiment_id"] == "exp-001"
        assert shown["outcome"] == "abandoned"
        assert shown["abandon_reason"] == scenario.reason
        assert shown["abandon_stage"] == scenario.stage
        assert shown["hypothesis"] == "scripted hypothesis"
        assert "measured_parent" not in shown


@dataclass
class Cause:
    scenario: str
    expected: str


CAUSES = [
    Cause("check", "surfaces/broken.yaml: Invalid YAML"),
    Cause("repair", "exit_code: 1"),
]


@pytest.mark.parametrize("cause", CAUSES, ids=lambda c: c.scenario)
class TestAnAbandonedMarkerRecordsTheActualCause:
    """R3: the validation or runner failure text is committed, read back from a fresh clone, and
    shown by ``clo show``; the reason, stage and counts stay beside it."""

    def test_the_cause_is_in_the_marker_and_in_show(self, tmp_path: Path, cause: Cause) -> None:
        scenario = SCENARIOS[cause.scenario]
        plugin, branch = _run(tmp_path, scenario)
        marker = get_experiment_log(branch, cwd=plugin.repo)[0]
        clone = _clone(plugin, tmp_path / "scratch")

        shown = json.loads(_cli(clone, "show", marker.commit_sha, "--output", "json").output)

        assert cause.expected in marker.abandon_cause
        assert cause.expected in shown["abandon_cause"]
        assert cause.expected in _cli(clone, "show", marker.commit_sha).output
        assert (shown["abandon_reason"], shown["abandon_stage"]) == (
            scenario.reason,
            scenario.stage,
        )


class TestTheCauseOfAMalformedReplyIsRecorded:
    def test_an_unusable_reply_leaves_the_turn_failure_text(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)

        with scripted_run(
            plugin, {"exp-001": [steps(7)]}, invalid_kinds=frozenset({"opening"})
        ):
            optimize_api(plugin, "run-malformed")

        (marker,) = get_experiment_log(experiment_branch("run-malformed"), cwd=plugin.repo)
        assert marker.abandon_reason == "proposal_malformed"
        assert "turn ended without a structured reply" in marker.abandon_cause


class TestTheCauseIsBoundedAndTheCredentialIsMasked:
    def test_a_long_cause_is_cut_at_the_trace_limit(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        many = both(
            *(write(f"surfaces/b{n:02}.yaml", f"key: [{REJECTED}{n}\n") for n in range(40))
        )

        with scripted_run(plugin, {"exp-001": [many]}):
            optimize_api(plugin, "run-long")

        (marker,) = get_experiment_log(experiment_branch("run-long"), cwd=plugin.repo)
        assert marker.abandon_reason == "check_burnout"
        assert 0 < len(marker.abandon_cause) <= CAUSE_LIMIT

    def test_the_optimizer_credential_never_reaches_the_record(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        leaky = write("surfaces/a.yaml", f"key: [{SYNTHETIC_KEY}\n")

        with scripted_run(plugin, {"exp-001": [leaky]}):
            optimize_api(plugin, "run-key")

        branch = experiment_branch("run-key")
        (marker,) = get_experiment_log(branch, cwd=plugin.repo)
        assert "Invalid YAML" in marker.abandon_cause and "***" in marker.abandon_cause
        assert SYNTHETIC_KEY not in git("show", marker.commit_sha, cwd=plugin.repo)


class TestAnAbandonedChangeUnderAnExperimentRecordsItsRequest:
    def test_the_marker_names_the_instruction_it_was_asked_to_apply(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=2)
        request = "TRY-THIS\n" + "and the long tail\n" * 200 + "END-OF-REQUEST"

        script = {
            "exp-001": [both(steps(5), REJECTED_FILES)],
            "exp-002": [steps(10)],
            "exp-003": [steps(7)],
        }
        with scripted_run(plugin, script):
            optimize_api(plugin, "run-req", instruction=request, experiment=True)

        marker = get_experiment_log(experiment_branch("run-req"), cwd=plugin.repo)[0]
        assert marker.outcome == "abandoned"
        assert marker.request == request
