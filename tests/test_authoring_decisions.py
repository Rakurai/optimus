"""Authoring protections that wait on a decision (#135 design, decisions D1 and D2).

Drop a class here if its decision is declined; nothing else depends on it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app
from tests.run_start_support import stderr_error

cli = CliRunner(mix_stderr=False)


def _scaffold(parent: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(parent)
    done = cli.invoke(app, ["scaffold", "demo"])
    assert done.exit_code == 0, done.stderr
    return parent / "demo"


class TestAnInvalidLayoutIsNonzeroInEveryFormat:
    def test_scaffold_check_with_a_missing_runner_exits_nonzero_in_json(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        (plugin / "clo" / "runner.py").unlink()

        done = cli.invoke(
            app, ["scaffold-check", "--plugin-dir", str(plugin), "--output", "json"]
        )

        assert done.exit_code == 1
        assert "runner.py" in done.stdout + done.stderr


class TestAMisspelledPolicySettingIsRefusedByName:
    """An unknown key silently leaves its default in force, so a misspelled bound runs the whole
    default budget."""

    def test_optimize_refuses_before_any_work(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = _scaffold(tmp_path, monkeypatch)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        (plugin / "clo" / "policy.yaml").write_text(
            "objective:\n  primary_metric: accuracy\nstop_conditions:\n  max_iteration: 1\n"
        )

        done = cli.invoke(
            app, ["optimize", "--plugin-dir", str(plugin), "--output", "json"]
        )

        error = stderr_error(done)
        assert done.exit_code == 1
        assert error["code"] == "POLICY_INVALID"
        assert "max_iteration" in str(error["message"])
