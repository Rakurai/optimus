"""Behavior of the Git-recorded experiment (slice: recover the measured change from Git).

Each test reads Git directly (trees, trailers, clones) so the expected result does not depend on
how the loop records it. Expected scores are derived from the evaluator formula documented in
``tests/git_record_support.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.git_ops import get_diff_stat, get_diff_text, get_experiment_log
from clo.models.experiment import RunStatus
from clo.skills.history_explorer import search_experiments
from tests.git_record_support import (
    BASELINE_SCORE,
    FIFTEEN_STEPS_SCORE,
    SEVEN_STEPS_SCORE,
    SEVEN_STEPS_WITH_LORA_SCORE,
    Edit,
    Plugin,
    Script,
    both,
    branch_commits,
    delete,
    experiment_branch,
    file_at,
    git,
    rescore_from_fresh_clone,
    run_optimization,
    seed_plugin,
    steps,
    tree_files,
    write,
)

STRAY = write("plugin/stray.txt", "not part of the surface\n")
BROKEN_SURFACE_FILE = write("surfaces/broken.yaml", "key: [unclosed\n")


@pytest.fixture
def plugin(tmp_path: Path) -> Plugin:
    return seed_plugin(tmp_path)


def _commit_of(plugin: Plugin, run_id: str, experiment_id: str) -> str:
    (record,) = [
        r
        for r in get_experiment_log(experiment_branch(run_id), cwd=plugin.repo)
        if r.experiment_id == experiment_id
    ]
    return record.commit_sha


class TestExperimentCommitHoldsTheEvaluatedTree:
    """R1, R2: the commit is the surface the platform scored."""

    def test_seven_step_candidate_is_committed_and_rescoring_a_fresh_clone_reproduces_it(
        self, tmp_path: Path
    ) -> None:
        plugin_one = seed_plugin(tmp_path / "one", max_iterations=1)
        result = run_optimization(plugin_one, "run-r1", {"exp-001": [steps(7)]})
        assert result.status == RunStatus.completed

        sha = _commit_of(plugin_one, "run-r1", "exp-001")
        (record,) = get_experiment_log(experiment_branch("run-r1"), cwd=plugin_one.repo)

        assert file_at(plugin_one, sha, "surfaces/sampler.yaml") == "steps: 7"
        assert record.primary_after == SEVEN_STEPS_SCORE
        rescored = rescore_from_fresh_clone(plugin_one, sha, tmp_path / "scratch-r1")
        assert rescored == SEVEN_STEPS_SCORE

    def test_added_file_is_in_the_commit_tree(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(
            plugin,
            "run-add",
            {"exp-001": [both(steps(7), write("surfaces/lora.yaml", "rank: 8\n"))]},
        )
        sha = _commit_of(plugin, "run-add", "exp-001")

        assert file_at(plugin, sha, "surfaces/lora.yaml") == "rank: 8"
        assert file_at(plugin, sha, "surfaces/sampler.yaml") == "steps: 7"
        rescored = rescore_from_fresh_clone(plugin, sha, tmp_path / "scratch-add")
        assert rescored == SEVEN_STEPS_WITH_LORA_SCORE

    def test_deleted_file_is_absent_from_the_commit_tree(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        edit = both(steps(15), delete("surfaces/extra.yaml"))
        run_optimization(plugin, "run-del", {"exp-001": [edit]})
        sha = _commit_of(plugin, "run-del", "exp-001")

        assert "surfaces/extra.yaml" not in tree_files(plugin, sha)
        assert file_at(plugin, sha, "surfaces/sampler.yaml") == "steps: 15"
        rescored = rescore_from_fresh_clone(plugin, sha, tmp_path / "scratch-del")
        assert rescored == FIFTEEN_STEPS_SCORE

    def test_file_created_by_the_runner_during_execution_is_recorded(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(
            plugin,
            "run-runner",
            {"exp-001": [write("surfaces/sampler.yaml", "steps: 7\n# autolora\n")]},
        )
        sha = _commit_of(plugin, "run-runner", "exp-001")
        (record,) = get_experiment_log(experiment_branch("run-runner"), cwd=plugin.repo)

        assert record.primary_after == SEVEN_STEPS_WITH_LORA_SCORE
        assert file_at(plugin, sha, "surfaces/lora.yaml") == "rank: 8"

    def test_a_change_after_evaluation_is_never_recorded_as_the_evaluated_tree(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        result = run_optimization(
            plugin,
            "run-drift",
            {"exp-001": [steps(7)]},
            after_evaluation=steps(3),
        )
        branch = experiment_branch("run-drift")

        assert result.status == RunStatus.aborted
        assert get_experiment_log(branch, cwd=plugin.repo) == []
        for sha in branch_commits(plugin, branch):
            assert file_at(plugin, sha, "surfaces/sampler.yaml") != "steps: 3"


class TestCheckStageSeesAddedFiles:
    """R3: an added file is validated before it can be recorded."""

    @pytest.mark.parametrize(
        "added",
        [STRAY, BROKEN_SURFACE_FILE],
        ids=["outside-surface", "invalid-syntax-in-surface"],
    )
    def test_candidate_whose_added_file_violates_check_is_abandoned_not_recorded(
        self, tmp_path: Path, added: Edit
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
        script: Script = {"exp-001": [both(steps(7), added)]}
        result = run_optimization(plugin, "run-check", script)
        branch = experiment_branch("run-check")

        records = get_experiment_log(branch, cwd=plugin.repo)
        assert [r.outcome for r in records] == ["abandoned"]
        assert records[0].abandon_reason == "proposer_check_burnout"
        assert result.total_experiments == 0
        for sha in branch_commits(plugin, branch):
            assert "plugin/stray.txt" not in tree_files(plugin, sha)
            assert "surfaces/broken.yaml" not in tree_files(plugin, sha)

    def test_diff_helpers_report_untracked_added_files(self, git_repo: Path) -> None:
        (git_repo / "surfaces").mkdir()
        (git_repo / "surfaces" / "added.yaml").write_text("rank: 8\n")
        (git_repo / "README.md").write_text("# Test\nedited\n")

        assert sorted(get_diff_stat(cwd=git_repo)) == ["README.md", "surfaces/added.yaml"]
        text = get_diff_text(cwd=git_repo)
        assert "+rank: 8" in text
        assert "surfaces/added.yaml" in text

    def test_diff_helpers_ignore_run_artifacts(self, git_repo: Path) -> None:
        (git_repo / "clo" / "traces").mkdir(parents=True)
        (git_repo / "clo" / "traces" / "trace.json").write_text("{}")
        (git_repo / "clo" / "output" / "run-x").mkdir(parents=True)
        (git_repo / "clo" / "output" / "run-x" / "result.bin").write_bytes(b"\0" * 16)

        assert get_diff_stat(cwd=git_repo) == []
        assert get_diff_text(cwd=git_repo) == ""


class TestBaselineIsRecordedInGit:
    """R4."""

    def test_baseline_measurement_is_a_commit_on_the_run_branch(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-base", {"exp-001": [steps(7)]})
        branch = experiment_branch("run-base")

        baseline_messages = [
            git("log", "-1", "--format=%B", sha, cwd=plugin.repo)
            for sha in branch_commits(plugin, branch)
        ]
        recorded = [m for m in baseline_messages if "CLO-Baseline:" in m]
        assert len(recorded) == 1
        assert "CLO-Run: run-base" in recorded[0]
        assert "CLO-Primary-Metric: score" in recorded[0]
        assert f"CLO-Primary-After: {BASELINE_SCORE}" in recorded[0]
        records = get_experiment_log(branch, cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001"]
        assert records[0].primary_before == BASELINE_SCORE

    def test_restart_uses_the_recorded_baseline_instead_of_measuring_again(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        script: Script = {"exp-001": [steps(7)], "exp-002": [steps(5)]}
        run_optimization(plugin, "run-restart", script)
        assert plugin.baseline_evaluations() == 1

        policy = plugin.repo / "clo" / "policy.yaml"
        policy.write_text(policy.read_text().replace("max_iterations: 1", "max_iterations: 2"))
        run_optimization(plugin, "run-restart", script)

        assert plugin.baseline_evaluations() == 1
        records = get_experiment_log(experiment_branch("run-restart"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001", "exp-002"]
        assert records[1].primary_before == SEVEN_STEPS_SCORE


class TestPrimaryBeforeIsTheMeasuredParentsScore:
    """R5."""

    def test_after_a_comparable_regression_the_next_before_is_the_regressions_score(
        self, plugin: Plugin
    ) -> None:
        run_optimization(
            plugin,
            "run-regress",
            {"exp-001": [steps(30)], "exp-002": [write("surfaces/lora.yaml", "rank: 8\n")]},
        )
        first, second = get_experiment_log(experiment_branch("run-regress"), cwd=plugin.repo)

        assert (first.primary_before, first.primary_after) == (BASELINE_SCORE, 0.3)
        assert (second.primary_before, second.primary_after) == (0.3, 0.4)
        assert file_at(plugin, second.commit_sha, "surfaces/sampler.yaml") == "steps: 30"

    def test_after_a_zero_score_the_next_before_is_zero_and_zero_is_displayed(
        self, plugin: Plugin
    ) -> None:
        run_optimization(plugin, "run-zero", {"exp-001": [steps(40)], "exp-002": [steps(15)]})
        branch = experiment_branch("run-zero")
        first, second = get_experiment_log(branch, cwd=plugin.repo)

        assert first.primary_after == 0.0
        assert second.primary_before == 0.0
        listing = search_experiments(branch, str(plugin.repo))
        assert "[exp-001] SUCCESS | score=0.0" in listing
        assert "N/A" not in listing.splitlines()[0]

    def test_revise_marker_leaves_the_starting_surface_and_score_intact(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        run_optimization(
            plugin,
            "run-revise",
            {"exp-001": [steps(7)], "exp-002": [steps(0)], "exp-003": [steps(5)]},
        )
        branch = experiment_branch("run-revise")
        first, revised, third = get_experiment_log(branch, cwd=plugin.repo)

        assert revised.outcome == "revise"
        assert git("rev-parse", f"{revised.commit_sha}^{{tree}}", cwd=plugin.repo) == git(
            "rev-parse", f"{first.commit_sha}^{{tree}}", cwd=plugin.repo
        )
        assert third.primary_before == SEVEN_STEPS_SCORE

    def test_abandoned_marker_leaves_the_starting_surface_and_score_intact(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        run_optimization(
            plugin,
            "run-abandon",
            {"exp-001": [steps(7)], "exp-002": [STRAY], "exp-003": [steps(5)]},
        )
        branch = experiment_branch("run-abandon")
        first, marker, third = get_experiment_log(branch, cwd=plugin.repo)

        assert marker.outcome == "abandoned"
        assert git("rev-parse", f"{marker.commit_sha}^{{tree}}", cwd=plugin.repo) == git(
            "rev-parse", f"{first.commit_sha}^{{tree}}", cwd=plugin.repo
        )
        assert third.primary_before == SEVEN_STEPS_SCORE
        assert file_at(plugin, third.commit_sha, "surfaces/sampler.yaml") == "steps: 5"


class TestOnlyTheDeclaredSurfaceIsStaged:
    """R6."""

    def test_run_output_traces_and_unrelated_files_stay_out_of_every_commit(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        (plugin.repo / "NOTES.txt").write_text("scratch\n")
        run_optimization(plugin, "run-scope", {"exp-001": [steps(7)]})
        branch = experiment_branch("run-scope")
        sha = _commit_of(plugin, "run-scope", "exp-001")

        assert git("diff", "--name-only", f"{sha}^", sha, cwd=plugin.repo) == (
            "surfaces/sampler.yaml"
        )
        for commit in branch_commits(plugin, branch):
            leaked = [
                f
                for f in tree_files(plugin, commit)
                if f == "NOTES.txt" or f.startswith(("clo/output/", "clo/traces/"))
            ]
            assert leaked == []

    def test_a_fresh_clone_carries_no_run_output(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-clone", {"exp-001": [steps(7)]})
        clone = tmp_path / "clone"
        git("clone", "--quiet", str(plugin.repo), str(clone), cwd=tmp_path)

        objects = git("rev-list", "--objects", "--all", cwd=clone)
        assert "clo/output" not in objects
        assert "clo/traces" not in objects


def _legacy_branch(plugin: Plugin, run_id: str, primary_after: str) -> str:
    """A branch shaped like one written before baseline recording: no ``CLO-Baseline`` commit."""
    branch = experiment_branch(run_id)
    git("checkout", "--quiet", "-b", branch, cwd=plugin.repo)
    trailers = [
        f"CLO-Run: {run_id}",
        "CLO-Experiment: exp-001",
        "CLO-Outcome: success",
        "CLO-Primary-Metric: score",
        "CLO-Primary-Before: 0.55",
        f"CLO-Primary-After: {primary_after}",
    ]
    message = "clo-exp: legacy\n\nHypothesis:\nold\n\n" + "\n".join(trailers)
    git("commit", "--quiet", "--allow-empty", "-m", message, cwd=plugin.repo)
    git("checkout", "--quiet", "main", cwd=plugin.repo)
    return branch


class TestZeroIsAScore:
    def test_search_displays_a_zero_primary_after_as_a_score(self, plugin: Plugin) -> None:
        branch = _legacy_branch(plugin, "run-zero-display", "0.0")

        assert search_experiments(branch, str(plugin.repo)).startswith(
            "[exp-001] SUCCESS | score=0.0"
        )


class TestBranchWithoutBaselineRecord:
    def test_continuing_it_aborts_without_adding_commits_and_history_stays_readable(
        self, plugin: Plugin
    ) -> None:
        branch = _legacy_branch(plugin, "run-legacy", "0.6")
        before = branch_commits(plugin, branch)

        script: Script = {"exp-001": [steps(7)], "exp-002": [steps(7)]}
        result = run_optimization(plugin, "run-legacy", script)

        assert result.status == RunStatus.aborted
        assert branch_commits(plugin, branch) == before
        assert [r.experiment_id for r in get_experiment_log(branch, cwd=plugin.repo)] == [
            "exp-001"
        ]
