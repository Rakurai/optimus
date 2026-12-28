"""One reading of a reported metric, whichever way a platform reports it (#115; R4).

A config of an evaluator subprocess's JSON and a typed adapter's Python call share
:class:`~clo.models.evaluation.EvaluationResult`; a driven run with a direct Python adapter shows
the same classification reach the run's dispositions and that broken infrastructure halts.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from clo.models.evaluation import EvaluationResult
from clo.models.experiment import primary_problem
from tests.fixtures.measuring_adapter import (
    BOOL_PRIMARY,
    FAILS,
    KEY_RAISES,
    RAISED_TEXT,
    RAISES,
    RUN_KEY_RAISES,
    RUN_RAISES,
)
from tests.git_helpers import add_and_commit
from tests.git_record_support import experiment_branch, steps
from tests.platform_support import DECLARED_SECRET, DECLARED_VALUE, seed_recording_plugin
from tests.scripted_run import SYNTHETIC_KEY, optimize_cli, scripted_run, stderr_error

ADAPTER = "tests.fixtures.measuring_adapter:MeasuringAdapter"
HALTED = 2


class TestAMetricIsOnlyUsableAsAFiniteNumber:
    @pytest.mark.parametrize(
        ("value", "problem"),
        [
            (True, "malformed"),
            ("0.5", "malformed"),
            (None, "malformed"),
            (float("nan"), "nonfinite"),
            (10**400, "nonfinite"),
        ],
    )
    def test_an_unusable_value_is_named_and_kept_out_of_the_metrics(
        self, value: object, problem: str
    ) -> None:
        from_python = EvaluationResult.model_validate({"aggregate_metrics": {"score": value}})

        assert from_python.aggregate_metrics == {}
        assert from_python.unusable_metrics == {"score": problem}
        assert primary_problem(from_python, "score") == f"primary_{problem}"


    @pytest.mark.parametrize(
        "extra", [{"aggregate_metrics": {"score": 1.0}}, {"evidence_ref": None}]
    )
    def test_unjudged_is_media_alone(self, extra: dict[str, object]) -> None:
        payload = {"judgment": "unjudged", "aggregate_metrics": {}, "evidence_ref": "m.png"}
        EvaluationResult.model_validate(payload)

        with pytest.raises(ValueError, match="unjudged"):
            EvaluationResult.model_validate({**payload, **extra})


def _run(tmp_path: Path, script: dict[str, list[object]]):  # type: ignore[no-untyped-def]
    plugin, _ = seed_recording_plugin(tmp_path, max_abandoned=2)
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = ADAPTER
    manifest_path.write_text(json.dumps(manifest))
    add_and_commit("typed adapter", cwd=plugin.repo)
    with scripted_run(plugin, script, env={DECLARED_SECRET: DECLARED_VALUE}) as run:  # type: ignore[arg-type]
        done = optimize_cli(plugin, "--run-id", "run-m", "--output", "json")
    return plugin, run, done


class TestATypedAdapterIsHeldToTheSameDispositions:
    def test_a_candidate_with_a_malformed_primary_is_committed_unscored_with_its_other_metrics(
        self, tmp_path: Path
    ) -> None:
        script = {"exp-001": [steps(BOOL_PRIMARY)]}

        plugin, run, done = _run(tmp_path, script)

        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert (record.outcome, record.primary_after) == ("unscored", None)
        assert record.metrics_after == {"other": 0.0}
        assert not record.eligible
        assert run.kinds("exp-001") == ["opening", "evaluation"]

    def test_an_evaluator_that_raises_commits_the_try_unscored_and_halts_with_its_message(
        self, tmp_path: Path
    ) -> None:
        plugin, _, done = _run(tmp_path, {"exp-001": [steps(RAISES)]})

        assert done.exit_code == HALTED
        error = stderr_error(done)
        assert error["code"] == "infrastructure_halt"
        assert f"the evaluator raised RuntimeError: {RAISED_TEXT}" in str(error["message"])
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert (record.outcome, record.lesson) == ("unscored", "")

    def test_a_runner_that_raises_halts_without_a_commit_and_with_its_message(
        self, tmp_path: Path
    ) -> None:
        plugin, _, done = _run(tmp_path, {"exp-001": [steps(RUN_RAISES)]})

        assert done.exit_code == HALTED
        error = stderr_error(done)
        assert error["code"] == "infrastructure_halt"
        assert f"the runner raised RuntimeError: {RAISED_TEXT}" in str(error["message"])
        assert get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo) == []

    @pytest.mark.parametrize("fault", [KEY_RAISES, RUN_KEY_RAISES])
    def test_the_optimizer_credential_in_a_raised_message_is_masked_before_the_cut(
        self, tmp_path: Path, fault: int
    ) -> None:
        plugin, _, done = _run(tmp_path, {"exp-001": [steps(fault)]})

        shown = done.stderr + done.stdout
        assert done.exit_code == HALTED
        assert SYNTHETIC_KEY not in shown
        assert SYNTHETIC_KEY[:8] not in shown
        assert "***" in str(stderr_error(done)["message"])
        branch_text = subprocess.run(
            ["git", "log", "--all", "--format=%B"],
            cwd=plugin.repo, capture_output=True, text=True, check=True,
        ).stdout
        assert SYNTHETIC_KEY[:8] not in branch_text

    def test_a_change_with_a_broken_evaluator_commits_and_reports_the_scoring_error(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = seed_recording_plugin(tmp_path, max_abandoned=2)
        manifest_path = plugin.repo / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["platform"] = ADAPTER
        manifest_path.write_text(json.dumps(manifest))
        add_and_commit("typed adapter", cwd=plugin.repo)

        with scripted_run(
            plugin, {"exp-001": [steps(FAILS)]}, env={DECLARED_SECRET: DECLARED_VALUE}
        ):
            done = optimize_cli(
                plugin, "--run-id", "run-m", "--instruction", "x", "--output", "json"
            )

        assert done.exit_code == 0, done.stderr
        shown = json.loads(done.stdout)
        assert shown["completion_reason"] == "changed"
        assert shown["scoring_error"]
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert record.outcome == "unscored"


class TestAStandaloneRunnerOrEvaluatorFailure:
    @pytest.mark.parametrize(
        ("fault", "text"),
        [(RAISES, RAISED_TEXT), (FAILS, "unreachable"), (RUN_RAISES, RAISED_TEXT)],
    )
    def test_a_broken_adapter_is_a_clear_failure_that_reports_the_exception_text(
        self, tmp_path: Path, fault: int, text: str
    ) -> None:
        plugin, _ = seed_recording_plugin(tmp_path, secrets=())
        manifest_path = plugin.repo / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["platform"] = ADAPTER
        manifest_path.write_text(json.dumps(manifest))
        steps(fault)(plugin.repo)

        done = CliRunner(mix_stderr=False).invoke(
            app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert done.exit_code == 1
        assert text in str(stderr_error(done)["message"])
        assert done.exception is None or isinstance(done.exception, SystemExit)
