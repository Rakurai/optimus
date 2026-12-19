"""One reading of a reported metric, whichever way a platform reports it (#115; R4).

A config of an evaluator subprocess's JSON and a typed adapter's Python call share
:class:`~clo.models.evaluation.EvaluationResult`; a driven run with a direct Python adapter shows
the same classification reach the run's dispositions and that broken infrastructure halts.
"""

from __future__ import annotations

import json
import math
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
    LEAK,
    RAISES,
    RUN_RAISES,
)
from tests.git_helpers import add_and_commit
from tests.git_record_support import experiment_branch, steps
from tests.platform_support import DECLARED_SECRET, DECLARED_VALUE, seed_recording_plugin
from tests.scripted_run import optimize_cli, scripted_run, stderr_error

ADAPTER = "tests.fixtures.measuring_adapter:MeasuringAdapter"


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

    def test_json_and_python_read_alike_and_other_metrics_survive(self) -> None:
        wire = '{"aggregate_metrics": {"score": NaN, "a": 0, "b": 2.5, "c": "9"}}'

        from_json = EvaluationResult.model_validate(json.loads(wire))
        from_python = EvaluationResult(
            aggregate_metrics={"score": math.nan, "a": 0, "b": 2.5, "c": "9"}  # type: ignore[dict-item]
        )

        assert from_json == from_python
        assert from_json.aggregate_metrics == {"a": 0.0, "b": 2.5}
        assert from_json.unusable_metrics == {"score": "nonfinite", "c": "malformed"}

    def test_zero_is_a_usable_primary(self) -> None:
        result = EvaluationResult(aggregate_metrics={"score": 0})

        assert result.aggregate_metrics == {"score": 0.0}
        assert primary_problem(result, "score") is None

    def test_a_missing_primary_is_not_a_malformed_one(self) -> None:
        assert primary_problem(EvaluationResult(aggregate_metrics={"x": 1.0}), "score") == (
            "primary_missing"
        )

    @pytest.mark.parametrize("payload", [{}, {"aggregate_metrics": [1.0]}])
    def test_a_response_without_a_metrics_object_is_invalid_as_a_whole(
        self, payload: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match="aggregate_metrics"):
            EvaluationResult.model_validate(payload)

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

    def test_an_evaluator_that_raises_commits_the_try_unscored_and_halts_without_leaking_it(
        self, tmp_path: Path
    ) -> None:
        plugin, _, done = _run(tmp_path, {"exp-001": [steps(RAISES)]})

        assert done.exit_code == 2
        assert stderr_error(done)["code"] == "infrastructure_halt"
        assert LEAK not in done.stderr + done.stdout
        assert DECLARED_VALUE not in done.stderr + done.stdout
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert (record.outcome, record.lesson) == ("unscored", "")

    def test_a_runner_that_raises_halts_without_a_commit_and_without_leaking_it(
        self, tmp_path: Path
    ) -> None:
        plugin, _, done = _run(tmp_path, {"exp-001": [steps(RUN_RAISES)]})

        assert done.exit_code == 2
        assert stderr_error(done)["code"] == "infrastructure_halt"
        assert LEAK not in done.stderr + done.stdout
        assert DECLARED_VALUE not in done.stderr + done.stdout
        assert get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo) == []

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
    @pytest.mark.parametrize("fault", [RAISES, FAILS, RUN_RAISES])
    def test_a_broken_adapter_is_a_clear_failure_that_never_leaks_the_exception(
        self, tmp_path: Path, fault: int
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
        assert stderr_error(done)["message"]
        assert LEAK not in done.stderr + done.stdout
        assert done.exception is None or isinstance(done.exception, SystemExit)
