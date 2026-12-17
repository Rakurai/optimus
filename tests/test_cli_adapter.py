from __future__ import annotations

from pathlib import Path

import pytest

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest


FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _make_manifest(
    evaluator: str = "clo/evaluator.py", entrypoint: str = "plugin/run.py"
) -> Manifest:
    return Manifest(
        id="test-plugin",
        name="Test Plugin",
        runtime={"type": "cli", "entrypoint": f"python {entrypoint}"},
        evaluation={"evaluator": evaluator},
        surface=[],
    )


def _make_config(tmp_path: Path, *, output_dir: Path | None = None) -> ExecutionConfig:
    policy = tmp_path / "clo" / "policy.yaml"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text("objective:\n  primary_metric: accuracy\n")
    trace_dir = tmp_path / "clo" / "traces"
    return ExecutionConfig(
        project_dir=tmp_path, policy_path=policy, trace_dir=trace_dir, output_dir=output_dir
    )


@pytest.fixture
def plugin_dir(tmp_path: Path) -> Path:
    clo_dir = tmp_path / "clo"
    clo_dir.mkdir()
    (clo_dir / "manifest.json").write_text("{}")
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "run.py").write_text("print('hello')\n")
    return tmp_path


class TestValidate:
    def test_valid_plugin(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "trivial_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        errors = adapter.scaffold_check(plugin_dir, manifest)
        assert errors == []

    def test_missing_evaluator(self, plugin_dir: Path) -> None:
        adapter = CLISubprocessAdapter()
        manifest = _make_manifest(evaluator="clo/missing.py")
        errors = adapter.scaffold_check(plugin_dir, manifest)
        assert len(errors) == 1
        assert "not found" in errors[0].message.lower()

    def test_missing_entrypoint(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "trivial_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest(entrypoint="plugin/missing.py")
        errors = adapter.scaffold_check(plugin_dir, manifest)
        assert len(errors) == 1
        assert "entrypoint" in errors[0].message.lower()


class TestRunAndEvaluate:
    def test_successful_evaluation(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "trivial_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        result = adapter.run_and_evaluate(plugin_dir, manifest, config)
        assert result.aggregate_metrics["accuracy"] == 0.85
        assert result.evaluator_version == "1.0.0"

    def test_failing_evaluator(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "failing_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        result = adapter.run_and_evaluate(plugin_dir, manifest, config)
        assert result.aggregate_metrics == {}

    def test_invalid_json_output(self, plugin_dir: Path) -> None:
        (plugin_dir / "clo" / "evaluator.py").write_text("print('not json')\n")

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        result = adapter.run_and_evaluate(plugin_dir, manifest, config)
        assert result.aggregate_metrics == {}


class TestRunSplit:
    """Tests for the two-script run() / evaluate() contract."""

    def test_run_returns_runner_output(self, plugin_dir: Path) -> None:
        runner_src = FIXTURES_DIR / "trivial_runner.py"
        (plugin_dir / "clo" / "runner.py").write_text(runner_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        output = adapter.run(plugin_dir, manifest, config)
        assert output.exit_code == 0
        assert output.stdout  # non-empty

    def test_run_missing_runner_returns_error(self, plugin_dir: Path) -> None:
        # Probe the internal runner-script branch directly: the public
        # ``run()`` falls back to the legacy combined path when runner.py
        # is absent, so the missing-runner error message only surfaces from
        # the internal helper.
        adapter = CLISubprocessAdapter()
        config = _make_config(plugin_dir)

        output = adapter._run_runner_script(plugin_dir, config)
        assert output.exit_code != 0
        assert "runner.py not found" in output.stderr

    def test_evaluate_produces_metrics(self, plugin_dir: Path) -> None:
        runner_src = FIXTURES_DIR / "trivial_runner.py"
        evaluator_src = FIXTURES_DIR / "trivial_evaluator_new.py"
        (plugin_dir / "clo" / "runner.py").write_text(runner_src.read_text())
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        runner_output = adapter.run(plugin_dir, manifest, config)
        result = adapter.evaluate(runner_output, plugin_dir, manifest)
        assert result.aggregate_metrics["accuracy"] == 0.85
        assert result.evaluator_version == "2.0.0"

    def test_evaluate_with_failed_runner_returns_empty(self, plugin_dir: Path) -> None:
        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        failed_output = RunnerOutput(exit_code=1, stderr="runner failed")
        result = adapter.evaluate(failed_output, plugin_dir, manifest)
        assert result.aggregate_metrics == {}

    def test_output_dir_created_and_survives(self, plugin_dir: Path, tmp_path: Path) -> None:
        runner_src = FIXTURES_DIR / "trivial_runner.py"
        (plugin_dir / "clo" / "runner.py").write_text(runner_src.read_text())

        output_dir = tmp_path / "artifacts" / "run-001" / "exp-001"
        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir, output_dir=output_dir)

        output = adapter.run(plugin_dir, manifest, config)
        assert output.exit_code == 0
        assert output_dir.exists()

    def test_a_second_claim_of_the_same_output_is_refused_and_keeps_the_first_data(
        self, plugin_dir: Path, tmp_path: Path
    ) -> None:
        (plugin_dir / "clo" / "runner.py").write_text(
            (FIXTURES_DIR / "trivial_runner.py").read_text()
        )
        output_dir = tmp_path / "artifacts" / "run-001" / "exp-001"
        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir, output_dir=output_dir)

        assert adapter.run(plugin_dir, manifest, config).exit_code == 0
        (output_dir / "result.bin").write_bytes(b"first")
        refused = adapter.run(plugin_dir, manifest, config)

        assert refused.exit_code != 0
        assert "already claimed" in (refused.stderr or "")
        assert (output_dir / "result.bin").read_bytes() == b"first"

    def test_output_dir_none_does_not_fail(self, plugin_dir: Path) -> None:
        runner_src = FIXTURES_DIR / "trivial_runner.py"
        (plugin_dir / "clo" / "runner.py").write_text(runner_src.read_text())

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir, output_dir=None)

        output = adapter.run(plugin_dir, manifest, config)
        assert output.exit_code == 0

    def test_run_captures_stderr_from_underlying_process(self, plugin_dir: Path) -> None:
        """Runner contract (issue #13): adapters MUST surface the executing
        process's stderr in ``RunnerOutput.stderr``. The runner is the only
        component holding a live process handle; the failure_evaluator
        relies on this trace to distinguish runtime-error from rejected
        from output-missing failures.
        """
        runner = plugin_dir / "clo" / "runner.py"
        runner.write_text(
            "import sys\nsys.stderr.write('boom: synthetic failure trace\\n')\nsys.exit(2)\n"
        )

        adapter = CLISubprocessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        output = adapter.run(plugin_dir, manifest, config)
        assert output.exit_code == 2
        assert output.stderr is not None
        assert "boom: synthetic failure trace" in output.stderr
        # stdout was captured-and-empty, not uncaptured.
        assert output.stdout == ""
