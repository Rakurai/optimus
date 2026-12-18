"""The built-in two-script adapter, against the runner and evaluator fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _make_manifest(entrypoint: str = "plugin/run.py") -> Manifest:
    return Manifest(
        id="test-plugin",
        name="Test Plugin",
        runtime={"type": "cli", "entrypoint": f"python {entrypoint}"},
        surface=[],
    )


def _make_config(tmp_path: Path, *, output_dir: Path | None = None) -> ExecutionConfig:
    policy = tmp_path / "clo" / "policy.yaml"
    policy.write_text("objective:\n  primary_metric: accuracy\n")
    return ExecutionConfig(
        policy_path=policy, trace_dir=tmp_path / "clo" / "traces", output_dir=output_dir
    )


def _install(plugin_dir: Path, *, runner: str | None, evaluator: str | None) -> None:
    for name, fixture in (("runner.py", runner), ("evaluator.py", evaluator)):
        if fixture is not None:
            (plugin_dir / "clo" / name).write_text((FIXTURES_DIR / fixture).read_text())


@pytest.fixture
def plugin_dir(tmp_path: Path) -> Path:
    (tmp_path / "clo").mkdir()
    (tmp_path / "clo" / "manifest.json").write_text("{}")
    (tmp_path / "plugin").mkdir()
    (tmp_path / "plugin" / "run.py").write_text("print('hello')\n")
    return tmp_path


class TestScaffoldCheck:
    def test_a_complete_plugin_passes(self, plugin_dir: Path) -> None:
        _install(plugin_dir, runner="trivial_runner.py", evaluator="trivial_evaluator.py")

        assert CLISubprocessAdapter().scaffold_check(plugin_dir, _make_manifest()) == []

    def test_each_missing_script_and_a_missing_entrypoint_is_named(self, plugin_dir: Path) -> None:
        errors = CLISubprocessAdapter().scaffold_check(
            plugin_dir, _make_manifest(entrypoint="plugin/missing.py")
        )

        assert sorted(e.message for e in errors) == [
            "Entrypoint not found: plugin/missing.py",
            "Plugin script not found: clo/evaluator.py",
            "Plugin script not found: clo/runner.py",
        ]


class TestRunAndEvaluate:
    def test_run_then_evaluate_produces_metrics(self, plugin_dir: Path) -> None:
        _install(plugin_dir, runner="trivial_runner.py", evaluator="trivial_evaluator.py")
        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()

        output = adapter.run(plugin_dir, manifest, _make_config(plugin_dir))
        result = adapter.evaluate(output, plugin_dir, manifest)

        assert output.exit_code == 0
        assert result.aggregate_metrics["accuracy"] == 0.85
        assert result.evaluator_version == "2.0.0"

    def test_a_missing_runner_is_a_failed_run(self, plugin_dir: Path) -> None:
        output = CLISubprocessAdapter().run(
            plugin_dir, _make_manifest(), _make_config(plugin_dir)
        )

        assert output.exit_code != 0
        assert output.stderr is not None
        assert "runner.py not found" in output.stderr

    def test_the_runners_stderr_and_exit_code_are_captured(self, plugin_dir: Path) -> None:
        (plugin_dir / "clo" / "runner.py").write_text(
            "import sys\nsys.stderr.write('boom: synthetic failure trace\\n')\nsys.exit(2)\n"
        )

        output = CLISubprocessAdapter().run(
            plugin_dir, _make_manifest(), _make_config(plugin_dir)
        )

        assert output.exit_code == 2
        assert output.stderr is not None
        assert "boom: synthetic failure trace" in output.stderr
        assert output.stdout == ""

    def test_the_output_directory_is_created_for_the_runner(
        self, plugin_dir: Path, tmp_path: Path
    ) -> None:
        _install(plugin_dir, runner="trivial_runner.py", evaluator=None)
        output_dir = tmp_path / "artifacts" / "run-001" / "exp-001"

        CLISubprocessAdapter().run(
            plugin_dir, _make_manifest(), _make_config(plugin_dir, output_dir=output_dir)
        )

        assert output_dir.is_dir()

    @pytest.mark.parametrize(
        "evaluator_source",
        [
            "import sys\nsys.exit(1)\n",
            "print('not json')\n",
        ],
        ids=["failing evaluator", "output that is not an evaluation result"],
    )
    def test_an_evaluator_that_does_not_score_yields_no_metrics(
        self, plugin_dir: Path, evaluator_source: str
    ) -> None:
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_source)

        result = CLISubprocessAdapter().evaluate(
            RunnerOutput(exit_code=0, stdout="{}"), plugin_dir, _make_manifest()
        )

        assert result.aggregate_metrics == {}

    def test_a_failed_runner_is_not_evaluated(self, plugin_dir: Path) -> None:
        _install(plugin_dir, runner=None, evaluator="trivial_evaluator.py")

        result = CLISubprocessAdapter().evaluate(
            RunnerOutput(exit_code=1, stderr="runner failed"), plugin_dir, _make_manifest()
        )

        assert result.aggregate_metrics == {}
