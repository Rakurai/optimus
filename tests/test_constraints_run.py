"""Constraints decide eligibility before score, through a real run and the CLI (R3 to R7).

Each scenario is produced by the real ``optimize`` through the shared driver, read back from Git
and through ``clo history`` and ``clo show``. Verdicts, scores and evidence
references are written in each test's script (see ``tests/constraint_support.py``).
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from clo.models.experiment import RunStatus
from tests.constraint_support import observing, seed_constrained, state, state_text
from tests.git_record_support import Plugin, experiment_branch, run_optimization

runner = CliRunner()


def _cli(plugin: Plugin, *args: str) -> str:
    result = runner.invoke(app, [*args, "--plugin-dir", str(plugin.repo)])
    assert result.exit_code == 0, result.output
    return result.output


def _json(plugin: Plugin, *args: str) -> object:
    return json.loads(_cli(plugin, *args, "--output", "json"))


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


class TestAFeasibleLowerScoreBeatsAnInfeasibleHigherOne:
    """R4, R5: seed 0.40; A 0.90 with a failed constraint; B 0.60 all passed."""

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

    def test_the_next_try_starts_from_the_tip_whatever_the_last_one_scored(
        self, tmp_path: Path
    ) -> None:
        _, seen, _ = self._run(tmp_path)

        assert seen == [state_text(0.9, "ev-a", quality="failed")]

    def test_history_and_show_present_the_statuses_and_evidence(self, tmp_path: Path) -> None:
        plugin, _, _ = self._run(tmp_path)

        branch = experiment_branch("run-ab")
        history = _json(plugin, "history", "--branch", branch)
        first = history[0]["commit_sha"]
        shown = _json(plugin, "show", first)

        assert [(r["experiment_id"], r["constraints"], r["evidence_ref"]) for r in history] == [
            ("exp-001", {"quality": "failed"}, "ev-a"),
            ("exp-002", {"quality": "passed"}, "ev-b"),
        ]
        assert shown["constraints"] == {"quality": "failed"}
        assert shown["evidence_ref"] == "ev-a"
        assert "quality=failed" in _cli(plugin, "history", "--branch", branch).splitlines()[0]
        assert "quality=failed" in _cli(plugin, "show", first)


