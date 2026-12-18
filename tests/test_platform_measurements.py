"""What counts as a measurement, standalone and in a run (#108 revision 2; R2, R4).

The plugin of ``tests/platform_support.py`` plays each outcome a platform can produce, selected
by the sampler's step count. Standalone cases run ``clo evaluate`` with no model and no optimizer
settings; run cases drive ``clo optimize`` on the scripted conversation.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from tests.git_record_support import BASELINE_SCORE, Plugin, experiment_branch, steps
from tests.platform_support import (
    CRASH,
    DECLARED_SECRET,
    DECLARED_VALUE,
    FORBIDDEN_IN_CHILDREN,
    MALFORMED,
    MISSING_PRIMARY,
    NOT_A_RESULT,
    NOT_FINITE,
    UNJUDGED,
    UNSIGNALLED,
    Executions,
    seed_recording_plugin,
)
from tests.run_start_support import run_branches, stderr_error
from tests.scripted_run import ScriptedRun, Steps, optimize_cli, scripted_run

cli = CliRunner(mix_stderr=False)
SOME_EDIT: Steps = {"exp-001": [steps(7)]}
"""A usable edit, so a run that wrongly goes on to a conversation completes instead of failing on
an unscripted experiment."""


def _evaluate(repo: Path) -> Result:
    return cli.invoke(app, ["evaluate", "--plugin-dir", str(repo), "--output", "json"])


def _standalone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sampler_steps: int, *, credentials: bool
) -> tuple[Result, Executions]:
    """``clo evaluate`` on a plugin with no policy file, with a developer's usual credentials in
    the shell or none at all."""
    plugin, executions = seed_recording_plugin(tmp_path, secrets=())
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["secrets"] = {"required": [], "optional": [DECLARED_SECRET]}
    manifest_path.write_text(json.dumps(manifest))
    (plugin.repo / "clo" / "policy.yaml").unlink()
    steps(sampler_steps)(plugin.repo)
    for name in FORBIDDEN_IN_CHILDREN:
        if credentials:
            monkeypatch.setenv(name, "ambient-credential")
        else:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(DECLARED_SECRET, DECLARED_VALUE)
    return _evaluate(plugin.repo), executions


class TestStandaloneEvaluation:
    """Unjudged media is a success with no score only when the platform says so; a broken runner
    or evaluator is a failure, and an empty metric map alone says neither."""

    def test_unjudged_media_succeeds_without_any_optimizer_settings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        done, _ = _standalone(tmp_path, monkeypatch, UNJUDGED, credentials=False)

        assert done.exit_code == 0, done.stderr
        result = json.loads(done.stdout)
        assert result["judgment"] == "unjudged"
        assert result["aggregate_metrics"] == {}
        assert Path(result["evidence_ref"]).read_text() == f"steps={UNJUDGED}"

    def test_the_children_see_the_declared_value_and_no_credential_the_shell_carries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        done, executions = _standalone(tmp_path, monkeypatch, UNJUDGED, credentials=True)

        assert done.exit_code == 0, done.stderr
        children = executions.all()
        assert [c.role for c in children] == ["runner", "evaluator"]
        for child in children:
            assert "PATH" in child.env
            assert FORBIDDEN_IN_CHILDREN.isdisjoint(child.env), child.role
        assert children[0].env[DECLARED_SECRET] == DECLARED_VALUE

    def test_a_failure_is_never_reported_as_an_empty_or_unjudged_result(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, sampler_steps in (
            ("runner", 0),
            ("evaluator exits nonzero", CRASH),
            ("evaluator prints no result", NOT_A_RESULT),
            ("empty metrics with no unjudged signal", UNSIGNALLED),
        ):
            done, _ = _standalone(tmp_path / name.replace(" ", "-"), monkeypatch, sampler_steps,
                                  credentials=False)

            assert done.exit_code != 0, name
            assert "aggregate_metrics" not in done.stdout, name
            assert str(stderr_error(done)["message"]).strip(), name


def _run(
    tmp_path: Path,
    script: Steps,
    *,
    max_iterations: int = 1,
    max_abandoned: int | None = None,
    baseline_steps: int | None = None,
) -> tuple[Plugin, Executions, ScriptedRun, Result]:
    plugin, executions = seed_recording_plugin(
        tmp_path / "p",
        max_iterations=max_iterations,
        max_abandoned=max_abandoned,
        baseline_steps=baseline_steps,
    )
    with scripted_run(plugin, script, env={DECLARED_SECRET: DECLARED_VALUE}) as run:
        done = optimize_cli(plugin, "--run-id", "run-m", "--output", "json")
    return plugin, executions, run, done


class TestTheBaselineMustCarryAUsableConfiguredPrimary:
    def test_a_result_without_a_usable_primary_aborts_before_a_conversation(
        self, tmp_path: Path
    ) -> None:
        for name, baseline_steps in (
            ("the primary is missing", MISSING_PRIMARY),
            ("the primary is not a number", MALFORMED),
            ("the primary is not finite", NOT_FINITE),
            ("the media is signalled unjudged", UNJUDGED),
        ):
            plugin, _, run, done = _run(
                tmp_path / name.replace(" ", "-"), SOME_EDIT, baseline_steps=baseline_steps
            )

            assert run.conversations == 0, name
            assert run_branches(plugin) == [], name
            assert done.exit_code == 0, (name, done.stderr)
            result = json.loads(done.stdout)
            assert result["status"] == "aborted", name
            assert result["stop_reason"].strip(), name

    def test_a_broken_evaluator_halts_before_a_conversation_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        """A nonzero exit and a reply that is no result object are both broken infrastructure."""
        for name, baseline_steps in (("exits nonzero", CRASH), ("prints no result", NOT_A_RESULT)):
            plugin, _, run, done = _run(
                tmp_path / name.replace(" ", "-"), SOME_EDIT, baseline_steps=baseline_steps
            )

            assert run.conversations == 0, name
            assert run_branches(plugin) == [], name
            assert done.exit_code == 2, (name, done.stdout)
            assert stderr_error(done)["code"], name

    def test_zero_is_a_usable_primary_and_an_unchanged_score_is_still_a_measurement(
        self, tmp_path: Path
    ) -> None:
        plugin, _, _, done = _run(tmp_path, {"exp-001": [steps(45)]}, baseline_steps=40)

        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert (record.primary_before, record.primary_after) == (0.0, 0.0)
        assert record.metrics_after == {"score": 0.0}


class TestACandidateMeasurementThatCannotBeUsed:
    def test_a_missing_malformed_or_nonfinite_primary_abandons_once_for_its_own_reason(
        self, tmp_path: Path
    ) -> None:
        script = {
            "exp-001": [steps(MISSING_PRIMARY)],
            "exp-002": [steps(MALFORMED)],
            "exp-003": [steps(NOT_FINITE)],
        }

        plugin, _, run, done = _run(tmp_path, script, max_iterations=3, max_abandoned=3)

        assert done.exit_code == 0, done.stderr
        records = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001", "exp-002", "exp-003"]
        assert {r.outcome for r in records} == {"abandoned"}
        assert len({r.abandon_reason for r in records}) == 3
        assert {r.primary_before for r in records} == {BASELINE_SCORE}
        for record in records:
            assert "repair" not in run.kinds(record.experiment_id)

    def test_a_broken_evaluator_halts_the_run_and_the_candidate_is_not_recorded(
        self, tmp_path: Path
    ) -> None:
        for name, candidate_steps in (("exits nonzero", CRASH), ("prints no result", NOT_A_RESULT)):
            plugin, _, _, done = _run(
                tmp_path / name.replace(" ", "-"), {"exp-001": [steps(candidate_steps)]}
            )

            assert done.exit_code == 2, (name, done.stdout)
            assert stderr_error(done)["code"], name
            assert get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo) == [], name
