"""Constraints decide eligibility before score, through a real run and the CLI (R3 to R7).

Each scenario is produced by the real ``optimize`` through the shared driver, read back from Git
and through ``clo history``, ``clo show`` and ``clo apply``. Verdicts, scores and evidence
references are written in each test's script (see ``tests/constraint_support.py``).
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from clo.models.experiment import RunStatus
from tests.constraint_support import message_of, observing, seed_constrained, state, state_text
from tests.git_record_support import (
    Plugin,
    branch_commits,
    experiment_branch,
    run_optimization,
    working_tree_bytes,
)

runner = CliRunner()


def _cli(plugin: Plugin, *args: str) -> str:
    result = runner.invoke(app, [*args, "--plugin-dir", str(plugin.repo)])
    assert result.exit_code == 0, result.output
    return result.output


def _json(plugin: Plugin, *args: str) -> object:
    return json.loads(_cli(plugin, *args, "--output", "json"))


def _surface_state(plugin: Plugin) -> str:
    return (plugin.repo / "surfaces" / "state.yaml").read_text()


class TestAnInfeasibleResultIsStillAnExperiment:
    """R3, R7."""

    def test_it_is_committed_with_its_metrics_statuses_and_evidence_and_succeeds(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.4, quality="passed"), max_iterations=1
        )

        result = run_optimization(
            plugin,
            "run-r3",
            {"exp-001": [state(0.9, "ev-a", quality="failed", audit="unverified")]},
        )

        assert result.status == RunStatus.completed
        (record,) = get_experiment_log(experiment_branch("run-r3"), cwd=plugin.repo)
        assert record.outcome == "measured"
        assert record.primary_after == 0.9
        assert record.metrics_after == {"score": 0.9}
        assert record.constraints == {"quality": "failed", "audit": "unverified"}
        assert record.evidence_ref == "ev-a"

    def test_the_commit_holds_one_constraint_trailer_each_and_the_evidence_trailer(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.4, quality="passed"), max_iterations=1
        )
        run_optimization(
            plugin,
            "run-trailers",
            {"exp-001": [state(0.9, "ev-a", quality="failed", audit="unverified")]},
        )

        message = message_of(plugin, experiment_branch("run-trailers"))

        lines = message.splitlines()
        assert lines.count("CLO-Constraint: quality=failed") == 1
        assert lines.count("CLO-Constraint: audit=unverified") == 1
        assert lines.count("CLO-Evidence: ev-a") == 1

    def test_a_result_without_constraints_or_evidence_commits_neither_trailer(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_constrained(tmp_path / "p", state_text(0.4), max_iterations=1)
        run_optimization(plugin, "run-plain", {"exp-001": [state(0.7)]})

        message = message_of(plugin, experiment_branch("run-plain"))

        assert "CLO-Constraint" not in message
        assert "CLO-Evidence" not in message

    def test_the_baseline_commit_records_its_constraints_and_evidence(self, tmp_path: Path) -> None:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.8, "ev-base", quality="unverified"), max_iterations=1
        )
        run_optimization(plugin, "run-base", {"exp-001": [state(0.3, quality="passed")]})

        baseline_sha = branch_commits(plugin, experiment_branch("run-base"))[-2]
        message = message_of(plugin, baseline_sha)

        assert "CLO-Baseline: measured" in message
        assert "CLO-Constraint: quality=unverified" in message.splitlines()
        assert "CLO-Evidence: ev-base" in message.splitlines()


class TestAFeasibleLowerScoreBeatsAnInfeasibleHigherOne:
    """R4, R5: baseline 0.40 feasible; A 0.90 with a failed constraint; B 0.60 all passed."""

    def _run(self, tmp_path: Path) -> tuple[Plugin, list[str], object]:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.4, quality="passed"), max_iterations=2
        )
        seen: list[str] = []
        result = run_optimization(
            plugin,
            "run-ab",
            {
                "exp-001": [state(0.9, "ev-a", quality="failed")],
                "exp-002": [observing(seen, state(0.6, "ev-b", quality="passed"))],
            },
        )
        return plugin, seen, result

    def test_b_is_the_best_experiment(self, tmp_path: Path) -> None:
        _, _, result = self._run(tmp_path)

        assert result.best_experiment is not None
        assert result.best_experiment.experiment_id == "exp-002"
        assert result.best_metrics == {"score": 0.6}

    def test_the_measured_parent_after_a_is_the_baseline_not_a(self, tmp_path: Path) -> None:
        plugin, seen, _ = self._run(tmp_path)

        assert seen == [state_text(0.4, quality="passed")]
        records = get_experiment_log(experiment_branch("run-ab"), cwd=plugin.repo)
        assert [(r.experiment_id, r.primary_before) for r in records] == [
            ("exp-001", 0.4),
            ("exp-002", 0.4),
        ]

    def test_apply_installs_b(self, tmp_path: Path) -> None:
        plugin, _, _ = self._run(tmp_path)

        applied = _json(plugin, "apply")

        assert applied["applied"] is True
        assert applied["experiment"] == "exp-002"
        assert _surface_state(plugin) == state_text(0.6, "ev-b", quality="passed")

    def test_history_and_show_present_the_statuses_and_evidence(self, tmp_path: Path) -> None:
        plugin, _, _ = self._run(tmp_path)

        history = _json(plugin, "history")
        shown = _json(plugin, "show", "exp-001")

        assert [(r["experiment_id"], r["constraints"], r["evidence_ref"]) for r in history] == [
            ("exp-001", {"quality": "failed"}, "ev-a"),
            ("exp-002", {"quality": "passed"}, "ev-b"),
        ]
        assert shown["constraints"] == {"quality": "failed"}
        assert shown["evidence_ref"] == "ev-a"
        assert "quality=failed" in _cli(plugin, "history").splitlines()[0]
        assert "quality=failed" in _cli(plugin, "show", "exp-001")


class TestAnInfeasibleBaselineLosesToAnyFeasibleExperiment:
    def test_the_lower_scoring_feasible_experiment_is_best_and_is_installed(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.8, quality="unverified"), max_iterations=1
        )

        result = run_optimization(plugin, "run-infeasible-base", {"exp-001": [state(0.3, quality="passed")]})

        assert result.best_experiment is not None
        assert result.best_experiment.experiment_id == "exp-001"
        applied = _json(plugin, "apply")
        assert applied["applied"] is True
        assert applied["experiment"] == "exp-001"
        assert _surface_state(plugin) == state_text(0.3, quality="passed")


class TestStopConditionsIgnoreInfeasibleResults:
    """R6."""

    def test_an_infeasible_result_over_target_score_does_not_stop_the_run(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.4, quality="passed"), max_iterations=2, target_score=0.85
        )

        result = run_optimization(
            plugin,
            "run-target-infeasible",
            {
                "exp-001": [state(0.9, quality="failed")],
                "exp-002": [state(0.5, quality="passed")],
            },
        )

        assert result.total_experiments == 2
        assert result.stop_reason == "max_iterations reached (2)"

    def test_a_feasible_result_over_target_score_stops_the_run(self, tmp_path: Path) -> None:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.4, quality="passed"), max_iterations=3, target_score=0.85
        )

        result = run_optimization(
            plugin,
            "run-target-feasible",
            {
                "exp-001": [state(0.9, quality="passed")],
                "exp-002": [state(0.5, quality="passed")],
            },
        )

        assert result.total_experiments == 1
        assert result.stop_reason.startswith("target_score reached")


class TestNothingFeasibleImprovesApplyNamesWhy:
    """R5."""

    def _run(self, tmp_path: Path) -> Plugin:
        plugin = seed_constrained(
            tmp_path / "p", state_text(0.5, quality="passed"), max_iterations=1
        )
        run_optimization(plugin, "run-none", {"exp-001": [state(0.9, quality="failed")]})
        return plugin

    def test_json_reports_no_improvement_and_the_infeasibility_and_changes_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin = self._run(tmp_path)
        before = working_tree_bytes(plugin.repo)

        applied = _json(plugin, "apply")

        assert applied["applied"] is False
        assert applied["reason"] == "no_improvement"
        assert "infeasible" in applied["detail"].lower()
        assert working_tree_bytes(plugin.repo) == before

    def test_text_says_nothing_improved_and_names_infeasibility(self, tmp_path: Path) -> None:
        plugin = self._run(tmp_path)

        output = _cli(plugin, "apply")

        assert "No experiment improved on the baseline" in output
        assert "infeasible" in output.lower()


class TestARunWithoutConstraintsBehavesAsBefore:
    def test_the_best_is_the_highest_score_and_nothing_mentions_constraints(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_constrained(tmp_path / "p", state_text(0.4), max_iterations=2)
        result = run_optimization(
            plugin, "run-legacy-shape", {"exp-001": [state(0.9)], "exp-002": [state(0.6)]}
        )

        assert result.best_experiment is not None
        assert result.best_experiment.experiment_id == "exp-001"
        history = _json(plugin, "history")
        assert [(r["constraints"], r["evidence_ref"]) for r in history] == [({}, None), ({}, None)]
        assert "constraint" not in _cli(plugin, "history").lower()
        assert _json(plugin, "apply")["experiment"] == "exp-001"
