"""What counts as a measurement in a run (#108 revision 2; R2, R4).

The plugin of ``tests/platform_support.py`` plays each outcome a platform can produce, selected
by the sampler's step count. The cases drive ``clo optimize`` on the scripted conversation.
"""

from __future__ import annotations

from pathlib import Path

from click.testing import Result
from typer.testing import CliRunner

from clo.core.git_ops import get_experiment_log
from tests.git_record_support import Plugin, experiment_branch, steps
from tests.platform_support import (
    DECLARED_SECRET,
    DECLARED_VALUE,
    MALFORMED,
    MISSING_PRIMARY,
    NOT_FINITE,
    UNJUDGED,
    Executions,
    seed_recording_plugin,
)
from tests.scripted_run import ScriptedRun, Steps, optimize_cli, scripted_run

cli = CliRunner(mix_stderr=False)
"""A usable edit, so a run that wrongly goes on to a conversation completes instead of failing on
an unscripted experiment."""


def _run(
    tmp_path: Path,
    script: Steps,
    *,
    max_iterations: int = 1,
    max_abandoned: int | None = None,
) -> tuple[Plugin, Executions, ScriptedRun, Result]:
    plugin, executions = seed_recording_plugin(
        tmp_path / "p",
        max_iterations=max_iterations,
        max_abandoned=max_abandoned,
    )
    with scripted_run(plugin, script, env={DECLARED_SECRET: DECLARED_VALUE}) as run:
        done = optimize_cli(plugin, "--run-id", "run-m", "--output", "json")
    return plugin, executions, run, done


class TestZeroIsAScore:
    def test_zero_is_a_usable_primary(self, tmp_path: Path) -> None:
        plugin, _, _, done = _run(tmp_path, {"exp-001": [steps(45)]})

        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert (record.outcome, record.primary_after) == ("measured", 0.0)
        assert record.metrics_after == {"score": 0.0}
        assert record.eligible


class TestACandidateMeasurementThatCannotBeUsed:
    def test_a_missing_malformed_or_nonfinite_primary_is_committed_unscored_without_a_repair(
        self, tmp_path: Path
    ) -> None:
        script = {
            "exp-001": [steps(MISSING_PRIMARY)],
            "exp-002": [steps(MALFORMED)],
            "exp-003": [steps(NOT_FINITE)],
            "exp-004": [steps(UNJUDGED)],
        }

        plugin, _, run, done = _run(tmp_path, script, max_iterations=4)

        assert done.exit_code == 0, done.stderr
        records = get_experiment_log(experiment_branch("run-m"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001", "exp-002", "exp-003", "exp-004"]
        assert {r.outcome for r in records} == {"unscored"}
        assert {r.primary_after for r in records} == {None}
        assert not any(r.eligible for r in records)
        assert records[3].evidence_ref
        for record in records:
            assert "repair" not in run.kinds(record.experiment_id)

