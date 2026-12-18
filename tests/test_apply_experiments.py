"""Behavior of ``clo apply`` against the Git record (slice: apply only a strict improvement).

Each scenario is produced by the real ``optimize`` through the shared driver and read back
through the CLI. Fresh-clone scenarios use a real ``file://`` clone, whose only experiment refs are
remote-tracking. Expected scores come from the evaluator formula in ``tests/git_record_support.py``:
baseline 0.55; 7 steps 0.875; 10 steps 0.8; 30 steps 0.3 (a regression); 40 steps 0.0.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
    delete,
    experiment_branch,
    fresh_clone,
    git,
    legacy_branch,
    policy_yaml,
    run_optimization,
    seed_plugin,
    steps,
    working_tree_bytes,
    write,
)

runner = CliRunner()

NOTHING_IMPROVED = "No experiment improved on the baseline"
LOCATIONS = ["origin-checkout", "fresh-clone"]


def _apply(root: Path, *extra: str) -> Result:
    return runner.invoke(app, ["apply", "--plugin-dir", str(root), *extra])


def _apply_json(root: Path) -> Result:
    return _apply(root, "--output", "json")


def _where(plugin: Plugin, location: str, scratch: Path) -> Path:
    return plugin.repo if location == "origin-checkout" else fresh_clone(plugin, scratch)


def _minimize(plugin: Plugin) -> None:
    (plugin.repo / "clo" / "policy.yaml").write_text(
        policy_yaml(1).replace("maximize", "minimize")
    )
    add_and_commit("minimize the score", cwd=plugin.repo)


class TestApplyInstallsTheStrictBestOnAFreshClone:
    """R1, R2."""

    def test_a_fresh_clone_has_no_local_experiment_branch_and_apply_still_finds_the_run(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-fresh", {"exp-001": [steps(7)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")
        assert git("branch", "--list", "clo/*", cwd=clone) == ""

        result = _apply_json(clone)

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["applied"] is True
        assert data["experiment"] == "exp-001"
        assert (clone / "surfaces" / "sampler.yaml").read_text() == "steps: 7\n"

    def test_additions_and_deletions_are_installed_and_nothing_else_is_touched(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        edit = both(steps(7), write("surfaces/lora.yaml", "rank: 8\n"), delete("surfaces/extra.yaml"))
        run_optimization(plugin, "run-install", {"exp-001": [edit]})
        clone = fresh_clone(plugin, tmp_path / "scratch")
        (clone / "plugin" / "run.py").write_text("print('engineer edit')\n")
        (clone / "clo" / "traces").mkdir(parents=True)
        (clone / "clo" / "traces" / "trace.json").write_text('{"keep": true}')
        (clone / "clo" / "output" / "run-x").mkdir(parents=True)
        (clone / "clo" / "output" / "run-x" / "result.bin").write_bytes(b"\x01" * 32)
        (clone / "NOTES.txt").write_text("scratch\n")
        outside_surface = {
            rel: data
            for rel, data in working_tree_bytes(clone).items()
            if not rel.startswith("surfaces/")
        }

        result = _apply_json(clone)

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["applied"] is True
        assert sorted(data["written"]) == ["surfaces/lora.yaml", "surfaces/sampler.yaml"]
        assert data["deleted"] == ["surfaces/extra.yaml"]
        assert (clone / "surfaces" / "sampler.yaml").read_text() == "steps: 7\n"
        assert (clone / "surfaces" / "lora.yaml").read_text() == "rank: 8\n"
        assert not (clone / "surfaces" / "extra.yaml").exists()
        after = working_tree_bytes(clone)
        assert {r: d for r, d in after.items() if not r.startswith("surfaces/")} == outside_surface

    def test_the_best_experiment_is_installed_not_the_latest_one(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        run_optimization(plugin, "run-best", {"exp-001": [steps(7)], "exp-002": [steps(30)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")

        result = _apply_json(clone)

        assert json.loads(result.output)["experiment"] == "exp-001"
        assert (clone / "surfaces" / "sampler.yaml").read_text() == "steps: 7\n"

    def test_the_latest_run_branch_among_the_remote_tracking_refs_is_used(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-20260101-000000", {"exp-001": [steps(7)]})
        run_optimization(plugin, "run-20260102-000000", {"exp-001": [steps(10)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")

        result = _apply_json(clone)

        assert json.loads(result.output)["branch"].endswith(experiment_branch("run-20260102-000000"))
        assert (clone / "surfaces" / "sampler.yaml").read_text() == "steps: 10\n"

    def test_a_best_score_of_zero_is_installed_when_the_objective_makes_it_better(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        _minimize(plugin)
        run_optimization(plugin, "run-zero", {"exp-001": [steps(40)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")

        result = _apply_json(clone)

        data = json.loads(result.output)
        assert (data["applied"], data["experiment"]) == (True, "exp-001")
        assert (clone / "surfaces" / "sampler.yaml").read_text() == "steps: 40\n"


class TestNothingImprovedLeavesTheTreeByteIdentical:
    """R3, R5."""

    @pytest.mark.parametrize("location", LOCATIONS)
    def test_a_lone_comparable_regression_is_not_installed(
        self, tmp_path: Path, location: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-regress", {"exp-001": [steps(30)]})
        root = _where(plugin, location, tmp_path / "scratch")
        before = working_tree_bytes(root)

        result = _apply_json(root)

        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["applied"] is False
        assert data["reason"] == "no_improvement"
        assert data["baseline_score"] == BASELINE_SCORE
        assert (data["best_experiment"], data["best_score"]) == ("exp-001", 0.3)
        assert working_tree_bytes(root) == before

    @pytest.mark.parametrize("location", LOCATIONS)
    def test_a_tie_with_the_baseline_is_not_an_improvement(
        self, tmp_path: Path, location: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        tie = both(steps(18), delete("surfaces/extra.yaml"))
        run_optimization(plugin, "run-tie", {"exp-001": [tie]})
        root = _where(plugin, location, tmp_path / "scratch")
        before = working_tree_bytes(root)

        result = _apply_json(root)

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["applied"] is False
        assert working_tree_bytes(root) == before

    @pytest.mark.parametrize("location", LOCATIONS)
    def test_a_zero_score_that_the_objective_makes_worse_is_not_installed(
        self, tmp_path: Path, location: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-zero-worse", {"exp-001": [steps(40)]})
        root = _where(plugin, location, tmp_path / "scratch")
        before = working_tree_bytes(root)

        result = _apply_json(root)

        assert json.loads(result.output)["applied"] is False
        assert working_tree_bytes(root) == before

    def test_text_output_says_nothing_improved_and_exits_zero(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-text", {"exp-001": [steps(30)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")

        result = _apply(clone)

        assert result.exit_code == 0, result.output
        assert NOTHING_IMPROVED in result.output

    def test_applied_text_output_names_the_experiment(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-text-ok", {"exp-001": [steps(7)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")

        result = _apply(clone)

        assert result.exit_code == 0, result.output
        assert "exp-001" in result.output
        assert NOTHING_IMPROVED not in result.output


class TestReadCommandsFindRemoteTrackingRuns:
    """R1: discovery is shared, so ``clo show`` works on a fresh clone too."""

    def test_show_reads_the_latest_run_from_a_fresh_clone(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-show", {"exp-001": [steps(7)]})
        clone = fresh_clone(plugin, tmp_path / "scratch")

        shown = runner.invoke(
            app, ["show", "exp-001", "--plugin-dir", str(clone), "--output", "json"]
        )

        assert shown.exit_code == 0, shown.output
        assert json.loads(shown.output)["primary_after"] == SEVEN_STEPS_SCORE


class TestBranchWithoutBaselineRecord:
    """R4, R5."""

    def test_apply_refuses_with_a_distinct_error_and_an_untouched_tree(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        legacy_branch(plugin, "run-legacy", "0.9")
        before = working_tree_bytes(plugin.repo)

        result = _apply_json(plugin.repo)

        assert result.exit_code == 1
        error = json.loads(result.output)
        assert error["code"] == "NO_BASELINE_RECORD"
        assert "baseline" in error["message"]
        assert working_tree_bytes(plugin.repo) == before

    def test_show_and_search_stay_readable_for_the_same_branch(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        legacy_branch(plugin, "run-legacy", "0.9")

        shown = runner.invoke(
            app, ["show", "exp-001", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert shown.exit_code == 0, shown.output
        assert json.loads(shown.output)["experiment_id"] == "exp-001"


class TestMissingBranchKeepsItsOwnError:
    def test_no_experiment_branch_anywhere_is_the_existing_error_not_a_refusal(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")

        result = _apply_json(plugin.repo)

        assert result.exit_code == 1
        assert json.loads(result.output)["code"] == "NO_EXPERIMENTS"
