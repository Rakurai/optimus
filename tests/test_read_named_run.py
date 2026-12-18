"""``clo history --run`` and ``clo show --run`` read a named run, and a run in progress reads whole
(R6, R7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.models.experiment import RunStatus
from tests.git_record_support import (
    Edit,
    Plugin,
    fresh_clone,
    policy_yaml,
    run_optimization,
    seed_plugin,
    steps,
)
from tests.run_start_support import commit_all, read_cli, stderr_error

SEVEN_STEPS = 0.875
FIVE_STEPS = 0.925


def _two_runs(tmp_path: Path) -> Plugin:
    """``run-a`` has one experiment at 7 steps; the later ``run-b`` one at 5 steps."""
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    run_optimization(plugin, "run-a", {"exp-001": [steps(7)]})
    run_optimization(plugin, "run-b", {"exp-001": [steps(5)]})
    return plugin


def _history(plugin: Plugin, *args: str, cwd: Path | None = None) -> list[dict[str, object]]:
    done = read_cli(plugin, "history", *args, "-o", "json", cwd=cwd)
    assert done.exit_code == 0, done.stderr
    records: list[dict[str, object]] = json.loads(done.stdout)
    return records


class TestHistoryAndShowReadANamedRun:
    def test_history_run_lists_that_run_and_without_run_the_latest(self, tmp_path: Path) -> None:
        plugin = _two_runs(tmp_path)

        named = _history(plugin, "--run", "run-a")
        latest = _history(plugin)

        assert [(r["run_id"], r["primary_after"]) for r in named] == [("run-a", SEVEN_STEPS)]
        assert [(r["run_id"], r["primary_after"]) for r in latest] == [("run-b", FIVE_STEPS)]

    def test_history_text_output_of_a_named_run(self, tmp_path: Path) -> None:
        plugin = _two_runs(tmp_path)

        done = read_cli(plugin, "history", "--run", "run-a")

        assert done.exit_code == 0, done.stderr
        assert f"exp-001: scripted hypothesis (score: 0.55 → {SEVEN_STEPS})" in done.stdout

    def test_show_run_reads_the_experiment_of_that_run_with_its_diff(self, tmp_path: Path) -> None:
        plugin = _two_runs(tmp_path)

        done = read_cli(plugin, "show", "exp-001", "--run", "run-a", "-o", "json")

        assert done.exit_code == 0, done.stderr
        data = json.loads(done.stdout)
        assert (data["run_id"], data["primary_after"]) == ("run-a", SEVEN_STEPS)
        assert "+steps: 7" in data["diff"]

    def test_show_without_run_still_reads_the_latest_run(self, tmp_path: Path) -> None:
        plugin = _two_runs(tmp_path)

        done = read_cli(plugin, "show", "exp-001", "-o", "json")

        assert done.exit_code == 0, done.stderr
        assert json.loads(done.stdout)["run_id"] == "run-b"

    def test_show_run_reports_an_experiment_the_named_run_does_not_have(
        self, tmp_path: Path
    ) -> None:
        plugin = _two_runs(tmp_path)

        done = read_cli(plugin, "show", "exp-002", "--run", "run-a", "-o", "json")

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "NOT_FOUND"


class TestARemoteTrackingRunReadsLikeALocalOne:
    def test_history_and_show_in_a_clone_read_the_runs_it_only_tracks(
        self, tmp_path: Path
    ) -> None:
        plugin = _two_runs(tmp_path)
        clone = fresh_clone(plugin, tmp_path / "scratch")

        named = _history(plugin, "--run", "run-a", cwd=clone)
        shown = read_cli(plugin, "show", "exp-001", "--run", "run-a", "-o", "json", cwd=clone)

        assert [(r["run_id"], r["primary_after"]) for r in named] == [("run-a", SEVEN_STEPS)]
        assert shown.exit_code == 0, shown.stderr
        assert json.loads(shown.stdout)["primary_after"] == SEVEN_STEPS


class TestAnUnknownRunIsAnErrorThatNamesIt:
    @pytest.mark.parametrize("command", [("history",), ("show", "exp-001")])
    def test_json_error_code_and_message(self, tmp_path: Path, command: tuple[str, ...]) -> None:
        plugin = _two_runs(tmp_path)

        done = read_cli(plugin, *command, "--run", "run-zzz", "-o", "json")

        assert done.exit_code == 1
        error = stderr_error(done)
        assert error["code"] == "RUN_NOT_FOUND"
        assert "run-zzz" in str(error["message"])

    @pytest.mark.parametrize("command", [("history",), ("show", "exp-001")])
    def test_text_error_names_the_run(self, tmp_path: Path, command: tuple[str, ...]) -> None:
        plugin = _two_runs(tmp_path)

        done = read_cli(plugin, *command, "--run", "run-zzz")

        assert done.exit_code == 1
        assert "run-zzz" in done.stderr
        assert done.stdout == ""


class TestARunInProgressReadsWhole:
    """Between iterations of a scripted run, ``clo history --run`` lists exactly the experiments
    already completed, each whole. The reads happen inside the scripted proposer edits and the
    after-evaluation hook, which run mid-iteration while the loop is writing."""

    def _scripted_reads(self, tmp_path: Path) -> tuple[Plugin, dict[str, list[dict[str, object]]]]:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        (plugin.repo / "clo" / "policy.yaml").write_text(policy_yaml(2))
        commit_all(plugin, "two iterations")
        reads: dict[str, list[dict[str, object]]] = {}

        def reading(label: str, edit: Edit) -> Edit:
            def read_then_edit(worktree: Path) -> None:
                reads[label] = _history(plugin, "--run", "run-live")
                edit(worktree)

            return read_then_edit

        def after_evaluation(worktree: Path) -> None:
            reads[f"evaluated:{worktree.name.rsplit('-exp-', 1)[1]}"] = _history(
                plugin, "--run", "run-live"
            )

        result = run_optimization(
            plugin,
            "run-live",
            {
                "exp-001": [reading("during-1", steps(7))],
                "exp-002": [reading("between", steps(5))],
            },
            after_evaluation=after_evaluation,
        )
        assert result.status == RunStatus.completed
        reads["after"] = _history(plugin, "--run", "run-live")
        return plugin, reads

    def test_each_read_lists_exactly_the_completed_experiments(self, tmp_path: Path) -> None:
        _, reads = self._scripted_reads(tmp_path)

        ids = {label: [r["experiment_id"] for r in records] for label, records in reads.items()}

        assert ids == {
            "during-1": [],
            "evaluated:001": [],
            "between": ["exp-001"],
            "evaluated:002": ["exp-001"],
            "after": ["exp-001", "exp-002"],
        }

    def test_a_listed_experiment_is_a_whole_record(self, tmp_path: Path) -> None:
        _, reads = self._scripted_reads(tmp_path)

        (first,) = reads["between"]

        assert first["outcome"] == "measured"
        assert first["hypothesis"] == "scripted hypothesis"
        assert first["lesson"] == "scripted lesson"
        assert first["primary_after"] == SEVEN_STEPS
        assert first["commit_sha"]

    def test_the_latest_run_reads_the_same_without_run(self, tmp_path: Path) -> None:
        plugin, reads = self._scripted_reads(tmp_path)

        assert _history(plugin) == reads["after"]
