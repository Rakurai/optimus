"""Behavior of the abandoned marker's diagnostic (slice: abandoned iterations leave a diagnostic).

Each scenario is produced by the real ``optimize`` and read back from a fresh clone through
``clo show`` and ``clo history`` and from Git directly. Expected scores come from the evaluator
formula in ``tests/git_record_support.py``: baseline 0.55, 7 steps 0.875.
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
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Edit,
    Plugin,
    both,
    branch_commits,
    commit_message,
    experiment_branch,
    fresh_clone,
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
NEVER_RELEASED = [REJECTED, RAW, RUNNER_FAILURE, "scripted hypothesis"]

REJECTED_FILES = both(
    write("surfaces/broken.yaml", f"key: [{REJECTED}\n"),
    write("plugin/stray.txt", f"{REJECTED}\n"),
)


@dataclass
class Scenario:
    reason: str
    stage: str
    script: dict[str, list[Edit]]


# The malformed-Role scenarios (propose, evaluate_success, evaluate_failure) are retired: they
# injected unparseable Role output through the old client, which the conversation does not have.
# Slice 5 re-adds them as ``proposal_malformed`` and ``lesson_malformed`` through the stub gateway.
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


def _baseline_sha(plugin: Plugin, branch: str) -> str:
    (sha,) = [
        s for s in branch_commits(plugin, branch) if "CLO-Baseline:" in commit_message(plugin, s)
    ]
    return sha


def _cli(clone: Path, *args: str) -> Result:
    result = runner.invoke(app, [*args, "--plugin-dir", str(clone)])
    assert result.exit_code == 0, result.output
    return result


@pytest.mark.parametrize("name", SCENARIOS)
class TestAnAbandonedMarkerNamesWhatStopped:
    """R1: experiment, stage, reason and measured parent, from the marker alone."""

    def test_show_json_from_a_fresh_clone(self, tmp_path: Path, name: str) -> None:
        scenario = SCENARIOS[name]
        plugin, branch = _run(tmp_path, scenario)
        clone = fresh_clone(plugin, tmp_path / "scratch")

        shown = json.loads(_cli(clone, "show", "exp-001", "--output", "json").output)

        assert shown["experiment_id"] == "exp-001"
        assert shown["outcome"] == "abandoned"
        assert shown["abandon_reason"] == scenario.reason
        assert shown["abandon_stage"] == scenario.stage
        assert shown["measured_parent"] == _baseline_sha(plugin, branch)
        assert (shown["primary_metric"], shown["primary_before"]) == ("score", BASELINE_SCORE)

    def test_show_and_history_text_from_a_fresh_clone(self, tmp_path: Path, name: str) -> None:
        scenario = SCENARIOS[name]
        plugin, branch = _run(tmp_path, scenario)
        parent = _baseline_sha(plugin, branch)
        clone = fresh_clone(plugin, tmp_path / "scratch")

        shown = _cli(clone, "show", "exp-001").output
        listed = _cli(clone, "history").output

        assert "Experiment: exp-001" in shown
        assert f"Stage: {scenario.stage}" in shown
        assert f"Reason: {scenario.reason}" in shown
        assert f"Measured parent: {parent} (score 0.55)" in shown
        (line,) = [ln for ln in listed.splitlines() if "exp-001" in ln]
        assert scenario.stage in line
        assert scenario.reason in line
        assert parent[:7] in line


@pytest.mark.parametrize("name", SCENARIOS)
class TestAnAbandonedMarkerReleasesNothingOfTheEditOrTheTranscript:
    """R2."""

    def test_neither_the_marker_nor_any_output_carries_it(self, tmp_path: Path, name: str) -> None:
        plugin, branch = _run(tmp_path, SCENARIOS[name])
        clone = fresh_clone(plugin, tmp_path / "scratch")
        marker = get_experiment_log(branch, cwd=plugin.repo)[0]

        released = "\n".join(
            [
                commit_message(plugin, marker.commit_sha),
                git("show", marker.commit_sha, cwd=plugin.repo),
                _cli(clone, "show", "exp-001").output,
                _cli(clone, "show", "exp-001", "--output", "json").output,
                _cli(clone, "history").output,
                _cli(clone, "history", "--output", "json").output,
                marker.model_dump_json(),
            ]
        )

        for secret in NEVER_RELEASED:
            assert secret not in released
        assert marker.outcome == "abandoned"

    def test_the_marker_is_the_one_new_commit_and_holds_no_file_change(
        self, tmp_path: Path, name: str
    ) -> None:
        plugin, branch = _run(tmp_path, SCENARIOS[name])

        _, baseline, marker = branch_commits(plugin, branch)

        assert git("diff", "--name-only", baseline, marker, cwd=plugin.repo) == ""
        assert [r.commit_sha for r in get_experiment_log(branch, cwd=plugin.repo)] == [marker]

    def test_the_run_result_records_no_content_either(self, tmp_path: Path, name: str) -> None:
        scenario = SCENARIOS[name]
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        result = run_optimization(plugin, "run-abandon", scenario.script)

        dumped = json.dumps([e.model_dump() for e in result.experiments])

        for secret in NEVER_RELEASED:
            assert secret not in dumped


class TestTheMeasuredParentIsTheLatestSuccess:
    def test_a_marker_after_a_success_names_that_success_and_its_score(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        run_optimization(
            plugin,
            "run-abandon",
            {"exp-001": [steps(7)], "exp-002": [both(steps(5), REJECTED_FILES)]},
        )
        branch = experiment_branch("run-abandon")
        first, marker = get_experiment_log(branch, cwd=plugin.repo)
        clone = fresh_clone(plugin, tmp_path / "scratch")

        shown = json.loads(_cli(clone, "show", "exp-002", "--output", "json").output)

        assert marker.outcome == "abandoned"
        assert shown["measured_parent"] == first.commit_sha
        assert shown["primary_before"] == SEVEN_STEPS_SCORE
        assert shown["abandon_stage"] == "check"


class TestMarkersWrittenBeforeTheDiagnosticStayReadable:
    """R5: an old marker has no measured parent and may carry content; neither breaks reading."""

    @pytest.mark.parametrize(
        ("reason", "stage"),
        [
            ("proposal_malformed", "propose"),
            ("proposer_malformed", None),
        ],
        ids=["active_reason", "retired_reason_is_read_verbatim_without_a_stage"],
    )
    def test_show_and_history_read_it_without_releasing_its_content(
        self, tmp_path: Path, reason: str, stage: str | None
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-old", {"exp-001": [steps(7)]})
        branch = experiment_branch("run-old")
        tip = git("rev-parse", branch, cwd=plugin.repo)
        envelope = {"reason": reason, "last_raw_output": RAW, "retry_count": 3}
        message = (
            f"clo-abandoned: exp-002 ({reason})\n\n"
            f"```clo-abandon-envelope\n{json.dumps(envelope, indent=2)}\n```\n\n"
            "CLO-Run: run-old\nCLO-Experiment: exp-002\nCLO-Outcome: abandoned\n"
            f"CLO-Abandoned: {reason}\nCLO-Schema: 1"
        )
        tree = git("rev-parse", f"{tip}^{{tree}}", cwd=plugin.repo)
        marker = git("commit-tree", tree, "-p", tip, "-m", message, cwd=plugin.repo)
        git("update-ref", f"refs/heads/{branch}", marker, tip, cwd=plugin.repo)

        shown = _cli(plugin.repo, "show", "exp-002").output
        shown_json = json.loads(_cli(plugin.repo, "show", "exp-002", "--output", "json").output)
        listed = _cli(plugin.repo, "history").output

        assert f"Reason: {reason}" in shown
        assert "Measured parent: not recorded" in shown
        assert shown_json["abandon_reason"] == reason
        assert shown_json["measured_parent"] is None
        assert shown_json["abandon_stage"] == stage
        if stage is not None:
            assert f"Stage: {stage}" in shown
        assert "exp-002" in listed
        assert RAW not in shown + json.dumps(shown_json) + listed


class TestALabelNamesWhatHappenedNotWhoActed:
    def test_an_exhausted_check_counts_check_attempts(self, tmp_path: Path) -> None:
        plugin, branch = _run(tmp_path, SCENARIOS["check"])
        (marker,) = get_experiment_log(branch, cwd=plugin.repo)

        shown = _cli(plugin.repo, "show", "exp-001").output
        listed = _cli(plugin.repo, "history").output

        (detail,) = [ln for ln in shown.splitlines() if ln.startswith("Detail:")]
        assert str(marker.abandon_attempts) in detail
        assert "check" in detail.lower()
        assert "proposer" not in (shown + listed).lower()
