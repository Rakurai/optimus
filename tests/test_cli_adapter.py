from __future__ import annotations

from pathlib import Path

import pytest

from clo.adapters.cli_process import CLIProcessAdapter
from clo.models.evaluation import ExecutionConfig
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


def _make_config(tmp_path: Path) -> ExecutionConfig:
    policy = tmp_path / "clo" / "policy.yaml"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text("objective:\n  primary_metric: accuracy\n")
    trace_dir = tmp_path / "clo" / "traces"
    return ExecutionConfig(policy_path=policy, trace_dir=trace_dir)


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

        adapter = CLIProcessAdapter()
        manifest = _make_manifest()
        errors = adapter.validate(plugin_dir, manifest)
        assert errors == []

    def test_missing_evaluator(self, plugin_dir: Path) -> None:
        adapter = CLIProcessAdapter()
        manifest = _make_manifest(evaluator="clo/missing.py")
        errors = adapter.validate(plugin_dir, manifest)
        assert len(errors) == 1
        assert "not found" in errors[0].message.lower()

    def test_missing_entrypoint(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "trivial_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLIProcessAdapter()
        manifest = _make_manifest(entrypoint="plugin/missing.py")
        errors = adapter.validate(plugin_dir, manifest)
        assert len(errors) == 1
        assert "entrypoint" in errors[0].message.lower()


class TestRunAndEvaluate:
    def test_successful_evaluation(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "trivial_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLIProcessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        result = adapter.run_and_evaluate(plugin_dir, manifest, config)
        assert result.passed is True
        assert result.aggregate_metrics["accuracy"] == 0.85
        assert result.evaluator_version == "1.0.0"

    def test_failing_evaluator(self, plugin_dir: Path) -> None:
        evaluator_src = FIXTURES_DIR / "failing_evaluator.py"
        (plugin_dir / "clo" / "evaluator.py").write_text(evaluator_src.read_text())

        adapter = CLIProcessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        result = adapter.run_and_evaluate(plugin_dir, manifest, config)
        assert result.passed is False
        assert "exited with code 1" in (result.failure_summary or "")

    def test_invalid_json_output(self, plugin_dir: Path) -> None:
        (plugin_dir / "clo" / "evaluator.py").write_text("print('not json')\n")

        adapter = CLIProcessAdapter()
        manifest = _make_manifest()
        config = _make_config(plugin_dir)

        result = adapter.run_and_evaluate(plugin_dir, manifest, config)
        assert result.passed is False
        assert "parse" in (result.failure_summary or "").lower()
