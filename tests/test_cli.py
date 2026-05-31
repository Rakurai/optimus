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
