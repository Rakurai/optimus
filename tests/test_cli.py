from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli import app

runner = CliRunner()


@pytest.fixture
def work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


class TestInit:
    def test_creates_clo_directory(self, work_dir: Path) -> None:
        result = runner.invoke(app, ["init", "--plugin-dir", str(work_dir)])
        assert result.exit_code == 0
        assert (work_dir / "clo" / "manifest.json").exists()
        assert (work_dir / "clo" / "policy.yaml").exists()
        assert (work_dir / "clo" / "evaluator.py").exists()

    def test_json_output(self, work_dir: Path) -> None:
        result = runner.invoke(app, ["init", "--plugin-dir", str(work_dir), "--output", "json"])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["initialized"] is True


class TestScaffold:
    def test_creates_plugin(self, work_dir: Path) -> None:
        result = runner.invoke(app, ["scaffold", "my-plugin"])
        assert result.exit_code == 0
        plugin_dir = work_dir / "my-plugin"
        assert (plugin_dir / "clo" / "manifest.json").exists()
        assert (plugin_dir / "plugin" / "run.py").exists()
        assert (plugin_dir / "plugin" / "prompts" / "main.md").exists()

    def test_scaffold_passes_validate(self, work_dir: Path) -> None:
        runner.invoke(app, ["scaffold", "test-plugin"])
        result = runner.invoke(
            app, ["scaffold-check", "--plugin-dir", str(work_dir / "test-plugin")]
        )
        assert result.exit_code == 0


class TestValidate:
    def test_valid_plugin(self, work_dir: Path) -> None:
        runner.invoke(app, ["scaffold", "valid-plugin"])
        result = runner.invoke(
            app, ["scaffold-check", "--plugin-dir", str(work_dir / "valid-plugin")]
        )
        assert result.exit_code == 0

    def test_missing_manifest(self, work_dir: Path) -> None:
        result = runner.invoke(app, ["scaffold-check", "--plugin-dir", str(work_dir)])
        assert result.exit_code == 1

    def test_json_output(self, work_dir: Path) -> None:
        runner.invoke(app, ["scaffold", "json-plugin"])
        result = runner.invoke(
            app,
            ["scaffold-check", "--plugin-dir", str(work_dir / "json-plugin"), "--output", "json"],
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["valid"] is True


class TestEvaluate:
    def test_runs_evaluator(self, work_dir: Path) -> None:
        runner.invoke(app, ["scaffold", "eval-plugin"])
        result = runner.invoke(
            app, ["evaluate", "--plugin-dir", str(work_dir / "eval-plugin"), "--output", "json"]
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert "accuracy" in data["aggregate_metrics"]


class TestCLIAdapterRouting:
    """``scaffold-check`` and ``evaluate`` must resolve adapters through the
    registry — not instantiate :class:`CLISubprocessAdapter` directly. Without
    this, a manifest declaring ``platform: my-pkg:MyAdapter`` would silently
    get the CLI-subprocess implementation."""

    def test_scaffold_check_routes_through_registry(self, work_dir: Path) -> None:
        runner.invoke(app, ["scaffold", "routed-plugin"])
        plugin_dir = work_dir / "routed-plugin"
        manifest_path = plugin_dir / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["platform"] = "tests.fixtures.routing_adapter:RoutingAdapter"
        manifest_path.write_text(json.dumps(manifest))

        result = runner.invoke(
            app,
            ["scaffold-check", "--plugin-dir", str(plugin_dir), "--output", "json"],
        )
        # The routing adapter's scaffold_check returns a sentinel error, so
        # the command must surface it — proving the registry was consulted.
        data = json.loads(result.stdout)
        assert data["valid"] is False
        assert any("ROUTED-VIA-REGISTRY" in e for e in data["errors"])

    def test_evaluate_routes_through_registry(self, work_dir: Path) -> None:
        runner.invoke(app, ["scaffold", "routed-eval"])
        plugin_dir = work_dir / "routed-eval"
        manifest_path = plugin_dir / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["platform"] = "tests.fixtures.routing_adapter:RoutingAdapter"
        manifest_path.write_text(json.dumps(manifest))

        result = runner.invoke(
            app, ["evaluate", "--plugin-dir", str(plugin_dir), "--output", "json"]
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        # RoutingAdapter.evaluate returns a sentinel metric.
        assert data["aggregate_metrics"].get("routed_via_registry") == 1.0


class TestOptimizeTransientHalt:
    def test_exits_2_on_transient_halt(self, work_dir: Path) -> None:
        """When ``optimize`` returns ``status=aborted`` with a transient_halt
        stop_reason, the CLI exits with code 2 and emits structured stderr
        (PRD #17 Slice 1).
        """
        from unittest.mock import patch

        from clo.core.run_loop import RunResult, TransientHalt
        from clo.models.experiment import RunStatus

        # Need a real plugin layout so PluginContext.load succeeds before
        # optimize() is called.
        runner.invoke(app, ["scaffold", "halt-plugin"])

        halted = RunResult(
            run_id="run-halt-cli",
            status=RunStatus.aborted,
            stop_reason="connection refused",
            halt=TransientHalt(message="connection refused"),
        )

        # CliRunner mixes stderr into stdout by default. Build a fresh
        # runner with mix_stderr=False so we can assert on stderr directly.
        split_runner = CliRunner(mix_stderr=False)
        with patch("clo.cli.optimize_cmd.optimize", return_value=halted):
            result = split_runner.invoke(
                app,
                [
                    "optimize",
                    "--plugin-dir",
                    str(work_dir / "halt-plugin"),
                    "--output",
                    "json",
                ],
            )

        assert result.exit_code == 2
        assert "transient_halt" in result.stderr
        err = json.loads(result.stderr.strip())
        assert err["code"] == "transient_halt"
        assert "connection refused" in err["message"]


class TestLessons:
    def test_no_memory(self, work_dir: Path) -> None:
        result = runner.invoke(app, ["lessons", "--plugin-dir", str(work_dir)])
        assert result.exit_code == 0
        assert "No memory" in result.stdout

    def test_json_output(self, work_dir: Path) -> None:
        result = runner.invoke(app, ["lessons", "--plugin-dir", str(work_dir), "--output", "json"])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert "lessons" in data
