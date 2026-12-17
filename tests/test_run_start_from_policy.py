"""``--from``, ``--policy`` and the new-run-only rule (R2, R3, R5).

Run ``run-a`` is the source: its experiment has 7 steps and no ``surfaces/extra.yaml`` (score
1 - 7/40 = 0.825). The plugin's own HEAD then moves on to a different surface (30 steps, plus
``surfaces/lora.yaml``, score 0.25 + 0.05 + 0.1 = 0.40) and a changed file outside the surface, so
a baseline that came from the wrong tree shows in both the files and the score.
"""

from __future__ import annotations

import json
from pathlib import Path

from clo.core.git_ops import get_experiment_log
from clo.models.experiment import RunStatus
from tests.git_record_support import (
    BASELINE_SCORE,
    Plugin,
    branch_commits,
    caller_state,
    commit_message,
    experiment_branch,
    file_at,
    git,
    policy_yaml,
    seed_plugin,
    steps,
    tree_files,
)
from tests.run_start_support import (
    SOURCE_SURFACE_SCORE,
    commit_all,
    head_sha,
    optimize_cli,
    run_branches,
    source_run,
    stderr_error,
)

MOVED_ON_RUN_PY = "print('moved on')\n"


def _move_on(plugin: Plugin) -> None:
    """Commit a different surface and a different non-surface file on the plugin's branch."""
    steps(30)(plugin.repo)
    (plugin.repo / "surfaces" / "lora.yaml").write_text("rank: 8\n")
    (plugin.repo / "plugin" / "run.py").write_text(MOVED_ON_RUN_PY)
    commit_all(plugin, "move on")


def _blobs_outside_surfaces(plugin: Plugin, rev: str) -> dict[str, str]:
    """Path to blob id for every non-surface file, so binary files compare without decoding."""
    entries = git("ls-tree", "-r", rev, cwd=plugin.repo).splitlines()
    blobs = {}
    for entry in entries:
        meta, path = entry.split("\t", 1)
        if not path.startswith("surfaces/"):
            blobs[path] = meta
    return blobs


def _with_source(tmp_path: Path, max_iterations: int = 1) -> tuple[Plugin, str]:
    """The source run uses a one-iteration policy; the plugin's own policy then becomes
    ``max_iterations`` along with the other changes that move HEAD on."""
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    source = source_run(plugin)
    (plugin.repo / "clo" / "policy.yaml").write_text(policy_yaml(max_iterations))
    _move_on(plugin)
    return plugin, source


def _baseline_sha(plugin: Plugin, run_id: str) -> str:
    return branch_commits(plugin, experiment_branch(run_id))[-2]


class TestFromReplacesOnlyTheSurface:
    def test_the_baseline_tree_is_the_callers_head_with_the_surface_at_the_revision(
        self, tmp_path: Path
    ) -> None:
        plugin, source = _with_source(tmp_path)
        head = head_sha(plugin)

        done = optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", source)

        assert done.exit_code == 0, done.stderr
        baseline = _baseline_sha(plugin, "run-b")
        assert file_at(plugin, baseline, "surfaces/sampler.yaml") == "steps: 7"
        assert sorted(f for f in tree_files(plugin, baseline) if f.startswith("surfaces/")) == [
            "surfaces/sampler.yaml"
        ]
        assert file_at(plugin, baseline, "plugin/run.py") == MOVED_ON_RUN_PY.strip()
        assert _blobs_outside_surfaces(plugin, baseline) == _blobs_outside_surfaces(plugin, head)

    def test_the_baseline_is_the_replaced_surfaces_score_not_the_checkouts(
        self, tmp_path: Path
    ) -> None:
        plugin, source = _with_source(tmp_path)

        optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", source)

        message = commit_message(plugin, _baseline_sha(plugin, "run-b"))
        assert f"CLO-Primary-After: {SOURCE_SURFACE_SCORE}" in message.splitlines()
        (record,) = get_experiment_log(experiment_branch("run-b"), cwd=plugin.repo)
        assert record.primary_before == SOURCE_SURFACE_SCORE

    def test_the_first_experiment_starts_from_the_replaced_surface(self, tmp_path: Path) -> None:
        plugin, source = _with_source(tmp_path)
        seen: list[str] = []

        def observe(wt: Path) -> None:
            seen.append((wt / "surfaces" / "sampler.yaml").read_text())
            steps(5)(wt)

        optimize_cli(plugin, {"exp-001": [observe]}, "--run-id", "run-b", "--from", source)

        assert seen == ["steps: 7\n"]

    def test_the_baseline_commit_records_the_resolved_sha_in_a_from_trailer(
        self, tmp_path: Path
    ) -> None:
        plugin, source = _with_source(tmp_path)

        optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", source)

        message = commit_message(plugin, _baseline_sha(plugin, "run-b"))
        assert f"CLO-From: {source}" in message.splitlines()

    def test_a_branch_name_is_resolved_to_the_commit_it_names(self, tmp_path: Path) -> None:
        plugin, source = _with_source(tmp_path)

        optimize_cli(
            plugin,
            {"exp-001": [steps(5)]},
            "--run-id",
            "run-b",
            "--from",
            experiment_branch("run-a"),
        )

        message = commit_message(plugin, _baseline_sha(plugin, "run-b"))
        assert f"CLO-From: {source}" in message.splitlines()
        assert file_at(plugin, _baseline_sha(plugin, "run-b"), "surfaces/sampler.yaml") == (
            "steps: 7"
        )

    def test_the_callers_checkout_and_head_are_untouched(self, tmp_path: Path) -> None:
        plugin, source = _with_source(tmp_path)
        (plugin.repo / "NOTES.txt").write_text("engineer's scratch notes\n")
        before = caller_state(plugin)

        done = optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", source)

        assert done.exit_code == 0, done.stderr
        assert caller_state(plugin) == before

    def test_the_baseline_is_a_child_of_the_callers_head(self, tmp_path: Path) -> None:
        plugin, source = _with_source(tmp_path)
        head = head_sha(plugin)

        optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", source)

        assert git("rev-parse", f"{_baseline_sha(plugin, 'run-b')}^", cwd=plugin.repo) == head

    def test_without_from_the_revision_is_head_and_the_surface_is_the_checkouts(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _with_source(tmp_path)
        head = head_sha(plugin)

        optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b")

        baseline = _baseline_sha(plugin, "run-b")
        assert f"CLO-From: {head}" in commit_message(plugin, baseline).splitlines()
        assert file_at(plugin, baseline, "surfaces/sampler.yaml") == "steps: 30"
        assert "CLO-Primary-After: 0.4" in commit_message(plugin, baseline).splitlines()


class TestAnUnusableRevisionOrPolicyIsRefusedBeforeAnythingIsRecorded:
    def test_an_unknown_revision_is_refused_by_name(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        before = caller_state(plugin)

        done = optimize_cli(
            plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", "no-such-rev", "-o", "json"
        )

        assert done.exit_code == 1
        error = stderr_error(done)
        assert error["code"] == "INVALID_REV"
        assert "no-such-rev" in str(error["message"])
        assert run_branches(plugin) == []
        assert caller_state(plugin) == before

    def test_a_missing_policy_file_is_refused(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        done = optimize_cli(
            plugin,
            {"exp-001": [steps(5)]},
            "--run-id",
            "run-b",
            "--policy",
            str(tmp_path / "missing.yaml"),
            "-o",
            "json",
        )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "POLICY_NOT_FOUND"
        assert run_branches(plugin) == []


OTHER_POLICY = (
    "objective:\n  primary_metric: score\n  direction: minimize\n"
    "stop_conditions:\n  max_iterations: 5\n  target_score: 0.5\n"
)


class TestPolicyGivesTheRunsCriteria:
    """The plugin's own policy maximizes with ``max_iterations: 3`` and no target. The other file
    minimizes with target 0.5, which 30 steps (0.30) meets after one experiment."""

    def _run(self, tmp_path: Path) -> tuple[Plugin, Path, dict[str, object]]:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        other = tmp_path / "other.yaml"
        other.write_text(OTHER_POLICY)
        done = optimize_cli(
            plugin,
            {"exp-001": [steps(30)], "exp-002": [steps(25)], "exp-003": [steps(20)]},
            "--run-id",
            "run-p",
            "--policy",
            str(other),
            "-o",
            "json",
        )
        assert done.exit_code == 0, done.stderr
        return plugin, other, json.loads(done.stdout)

    def test_the_run_stops_on_the_given_files_conditions(self, tmp_path: Path) -> None:
        plugin, _, result = self._run(tmp_path)

        records = get_experiment_log(experiment_branch("run-p"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001"]
        assert result["stop_reason"] == "target_score reached (0.5)"

    def test_the_baseline_commit_snapshots_the_given_file(self, tmp_path: Path) -> None:
        plugin, _, _ = self._run(tmp_path)

        baseline = _baseline_sha(plugin, "run-p")

        assert file_at(plugin, baseline, "clo/policy.yaml") == OTHER_POLICY.rstrip("\n")

    def test_the_callers_policy_file_and_checkout_are_unchanged(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        other = tmp_path / "other.yaml"
        other.write_text(OTHER_POLICY)
        own_policy = (plugin.repo / "clo" / "policy.yaml").read_text()
        before = caller_state(plugin)

        optimize_cli(plugin, {"exp-001": [steps(30)]}, "--run-id", "run-p", "--policy", str(other))

        assert (plugin.repo / "clo" / "policy.yaml").read_text() == own_policy
        assert caller_state(plugin) == before

    def test_without_policy_the_plugins_own_file_is_used_and_snapshotted(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        own_policy = (plugin.repo / "clo" / "policy.yaml").read_text()

        optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-own")

        baseline = _baseline_sha(plugin, "run-own")
        assert file_at(plugin, baseline, "clo/policy.yaml") == own_policy.rstrip("\n")

    def test_policy_and_from_combine(self, tmp_path: Path) -> None:
        plugin, source = _with_source(tmp_path, max_iterations=3)
        other = tmp_path / "other.yaml"
        other.write_text(OTHER_POLICY)

        done = optimize_cli(
            plugin,
            {"exp-001": [steps(30)]},
            "--run-id",
            "run-pf",
            "--from",
            source,
            "--policy",
            str(other),
        )

        assert done.exit_code == 0, done.stderr
        baseline = _baseline_sha(plugin, "run-pf")
        assert file_at(plugin, baseline, "surfaces/sampler.yaml") == "steps: 7"
        assert file_at(plugin, baseline, "clo/policy.yaml") == OTHER_POLICY.rstrip("\n")
        assert BASELINE_SCORE != SOURCE_SURFACE_SCORE


class TestFromAndPolicyApplyOnlyToANewRun:
    def _existing(self, tmp_path: Path) -> tuple[Plugin, str, str]:
        plugin, source = _with_source(tmp_path)
        optimize_cli(plugin, {"exp-001": [steps(5)]}, "--run-id", "run-b", "--from", source)
        return plugin, source, git("rev-parse", experiment_branch("run-b"), cwd=plugin.repo)

    def test_continuing_a_run_with_from_is_refused_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin, source, tip = self._existing(tmp_path)
        before = caller_state(plugin)

        done = optimize_cli(
            plugin,
            {"exp-002": [steps(4)]},
            "--run-id",
            "run-b",
            "--from",
            source,
            "-o",
            "json",
        )

        assert done.exit_code == 1
        error = stderr_error(done)
        assert error["code"] == "RUN_EXISTS"
        assert "run-b" in str(error["message"])
        assert git("rev-parse", experiment_branch("run-b"), cwd=plugin.repo) == tip
        assert caller_state(plugin) == before

    def test_continuing_a_run_with_policy_is_refused_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin, _, tip = self._existing(tmp_path)
        other = tmp_path / "other.yaml"
        other.write_text(OTHER_POLICY)

        done = optimize_cli(
            plugin,
            {"exp-002": [steps(4)]},
            "--run-id",
            "run-b",
            "--policy",
            str(other),
            "-o",
            "json",
        )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "RUN_EXISTS"
        assert git("rev-parse", experiment_branch("run-b"), cwd=plugin.repo) == tip

    def test_continuing_without_either_flag_still_works(self, tmp_path: Path) -> None:
        plugin, _, _ = self._existing(tmp_path)
        policy = plugin.repo / "clo" / "policy.yaml"
        policy.write_text(policy.read_text().replace("max_iterations: 1", "max_iterations: 2"))
        commit_all(plugin, "allow two iterations")

        done = optimize_cli(plugin, {"exp-002": [steps(4)]}, "--run-id", "run-b")

        assert done.exit_code == 0, done.stderr
        records = get_experiment_log(experiment_branch("run-b"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001", "exp-002"]
        assert RunStatus.completed.value in done.stdout
