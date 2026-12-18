"""The baseline is measured in the run's own worktree, never in the engineer's checkout (R4).

``RUNNER`` in ``tests/git_record_support.py`` writes ``surfaces/lora.yaml`` into the directory it
runs in when the sampler mentions ``autolora``, so a measurement in the engineer's checkout leaves
a visible file there, and one in a worktree does not.
"""

from __future__ import annotations

from pathlib import Path

from clo.models.experiment import RunStatus
from tests.git_record_support import (
    Plugin,
    caller_state,
    git,
    run_optimization,
    seed_plugin,
    steps,
    worktree_paths,
    write,
)
from tests.run_start_support import commit_all, optimize_cli, stderr_error


def _autolora_plugin(tmp_path: Path) -> Plugin:
    """Baseline sampler: 20 steps, ``autolora``; the runner adds ``lora.yaml`` (+0.1)."""
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    (plugin.repo / "surfaces" / "sampler.yaml").write_text("steps: 20\nmode: autolora\n")
    commit_all(plugin, "autolora baseline")
    return plugin


class TestTheBaselineIsMeasuredAwayFromTheEngineersCheckout:
    def test_the_evaluator_never_runs_in_the_primary_checkout(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        run_optimization(plugin, "run-w", {"exp-001": [steps(7)]})

        assert plugin.evaluations_in_primary_checkout() == 0
        assert plugin.baseline_evaluations() == 1

    def test_the_baseline_measurement_runs_in_a_worktree_under_the_clo_worktree_directory(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        run_optimization(plugin, "run-w", {"exp-001": [steps(7)]})

        measured = [d for d in plugin.evaluated_dirs() if "-exp-" not in d.name]
        assert [d.parent.resolve() for d in measured] == [
            (plugin.repo / ".clo-worktrees").resolve()
        ]

    def test_side_effects_of_the_baseline_runner_stay_out_of_the_checkout(
        self, tmp_path: Path
    ) -> None:
        plugin = _autolora_plugin(tmp_path)
        before = caller_state(plugin)

        run_optimization(plugin, "run-w", {"exp-001": [steps(7)]})

        assert caller_state(plugin) == before
        assert not (plugin.repo / "surfaces" / "lora.yaml").exists()

    def test_a_baseline_runner_that_changes_the_surface_halts_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin = _autolora_plugin(tmp_path)
        before = caller_state(plugin)

        done = optimize_cli(plugin, {"exp-001": [steps(7)]}, "--run-id", "run-w", "--output", "json")

        assert done.exit_code == 2, done.stdout
        assert stderr_error(done)["code"]
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""
        assert caller_state(plugin) == before

    def test_the_baseline_worktree_is_gone_before_the_first_iteration_and_after_the_run(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        during_iteration: list[list[str]] = []

        def look(worktree: Path) -> None:
            during_iteration.append(sorted(p.name for p in worktree.parent.iterdir()))
            steps(7)(worktree)

        run_optimization(plugin, "run-w", {"exp-001": [look]})

        assert during_iteration == [["wt-run-w-exp-001"]]
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert list((plugin.repo / ".clo-worktrees").glob("*")) == []

    def test_a_baseline_with_no_metrics_aborts_cleanly_without_a_worktree_or_branch(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        (plugin.repo / "clo" / "evaluator.py").write_text(
            "import json\nprint(json.dumps({'aggregate_metrics': {}}))\n"
        )
        commit_all(plugin, "evaluator without metrics")

        result = run_optimization(plugin, "run-w", {"exp-001": [steps(7)]})

        assert result.status == RunStatus.aborted
        assert result.stop_reason.strip()
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""

    def test_a_restart_measures_nothing_again_and_uses_no_worktree_for_it(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-w", {"exp-001": [steps(7)]})
        policy = plugin.repo / "clo" / "policy.yaml"
        policy.write_text(policy.read_text().replace("max_iterations: 1", "max_iterations: 2"))
        commit_all(plugin, "allow two iterations")

        run_optimization(plugin, "run-w", {"exp-002": [write("surfaces/sampler.yaml", "steps: 5\n")]})

        assert plugin.baseline_evaluations() == 1
        assert plugin.evaluations_in_primary_checkout() == 0
