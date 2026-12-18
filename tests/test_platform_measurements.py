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
    MISSING_PRIMARY,
    NOT_A_RESULT,
    NOT_FINITE,
    UNJUDGED,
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
    """An unjudged run is a success with no score; a broken runner or evaluator is a failure, and
    both can show the same empty metrics."""

    def test_unjudged_media_succeeds_without_any_optimizer_settings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        done, _ = _standalone(tmp_path, monkeypatch, UNJUDGED, credentials=False)

        assert done.exit_code == 0, done.stderr
        result = json.loads(done.stdout)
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

    def test_a_broken_runner_or_evaluator_fails_each_with_its_own_reason(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reasons = []
        for name, sampler_steps in (
            ("runner", 0),
            ("evaluator exits nonzero", CRASH),
            ("evaluator prints no result", NOT_A_RESULT),
        ):
            done, _ = _standalone(tmp_path / name.replace(" ", "-"), monkeypatch, sampler_steps,
                                  credentials=False)

            assert done.exit_code != 0, name
            assert "aggregate_metrics" not in done.stdout, name
            message = str(stderr_error(done)["message"])
            assert message.strip(), name
            reasons.append(message)

        assert len(set(reasons)) == 3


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
    def test_an_unusable_baseline_aborts_before_a_conversation_and_missing_malformed_and_nonfinite_differ(
        self, tmp_path: Path
    ) -> None:
        reasons = {}
        for name, baseline_steps in (
            ("the primary is missing", MISSING_PRIMARY),
            ("the output is not a result", NOT_A_RESULT),
            ("the primary is not finite", NOT_FINITE),
            ("the media is unjudged", UNJUDGED),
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
            reasons[name] = result["stop_reason"]

        distinct = [reasons[name] for name in list(reasons)[:3]]
        assert len(set(distinct)) == len(distinct), reasons

    def test_a_broken_evaluator_halts_before_a_conversation_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin, _, run, done = _run(tmp_path, SOME_EDIT, baseline_steps=CRASH)

        assert run.conversations == 0
        assert run_branches(plugin) == []
        assert done.exit_code == 2, done.stdout
        assert stderr_error(done)["code"]

    def test_zero_is_a_usable_primary_and_an_unchanged_score_is_still_a_measurement(
        self, tmp_path: Path
    ) -> None:
        plugin, _, _, done = _run(tmp_path, {"exp-001": [steps(45)]}, baseline_steps=40)

        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert record.outcome == "success"
        assert (record.primary_before, record.primary_after) == (0.0, 0.0)


class TestACandidateMeasurementThatCannotBeUsed:
    def test_a_missing_malformed_or_nonfinite_primary_abandons_once_for_its_own_reason(
        self, tmp_path: Path
    ) -> None:
        script = {
            "exp-001": [steps(MISSING_PRIMARY)],
            "exp-002": [steps(NOT_A_RESULT)],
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
        plugin, _, _, done = _run(tmp_path, {"exp-001": [steps(CRASH)]})

        assert done.exit_code == 2, done.stdout
        assert stderr_error(done)["code"]
        assert get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo) == []
