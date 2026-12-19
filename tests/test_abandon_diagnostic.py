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

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from tests.git_record_support import (
    Edit,
    Plugin,
    both,
    commit_message,
    experiment_branch,
    git,
    run_optimization,
    seed_plugin,
    steps,
    write,
)

runner = CliRunner()

REJECTED = "SENTINEL_REJECTED_EDIT"
RAW = "SENTINEL_RAW_MODEL_OUTPUT"
RUNNER_FAILURE = "SENTINEL_RUNNER_FAILURE"
NEVER_RELEASED = [REJECTED, RAW, RUNNER_FAILURE]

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


@pytest.mark.parametrize("name", SCENARIOS)
class TestAnAbandonedMarkerReleasesNothingOfTheEditOrTheTranscript:
    """R2."""

    def test_neither_the_marker_nor_any_output_carries_it(self, tmp_path: Path, name: str) -> None:
        plugin, branch = _run(tmp_path, SCENARIOS[name])
        clone = _clone(plugin, tmp_path / "scratch")
        marker = get_experiment_log(branch, cwd=plugin.repo)[0]

        released = "\n".join(
            [
                commit_message(plugin, marker.commit_sha),
                git("show", marker.commit_sha, cwd=plugin.repo),
                _cli(clone, "show", marker.commit_sha).output,
                _cli(clone, "show", marker.commit_sha, "--output", "json").output,
                _cli(clone, "history", "--branch", f"origin/{branch}").output,
                _cli(clone, "history", "--branch", f"origin/{branch}", "--output", "json").output,
                marker.model_dump_json(),
            ]
        )

        for secret in NEVER_RELEASED:
            assert secret not in released
        assert marker.outcome == "abandoned"


