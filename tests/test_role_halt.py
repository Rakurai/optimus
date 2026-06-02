"""Planner schema burnout halts the chain (ADR-0009).

Covers the three layers of the halt path:

1. The driver raises :class:`clo.core.role_spec.RoleHalt` when a
   ``schema_burnout="halt"`` Role exhausts its retry budget.
2. The run loop catches the exception alongside
   :class:`clo.llm.TransientCallError`, populates ``RunResult.halt`` with
   a typed :class:`~clo.core.run_loop.RoleHalt` payload, and never
   commits an abandoned-iteration marker for the halted Role.
3. The CLI dispatches on the halt union's discriminator and exits with
   code 2 — symmetric with transient halt.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typer.testing import CliRunner

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.core.git_ops import get_experiment_log
from clo.core.plugin_context import PluginContext
from clo.core.role_spec import RoleHalt
from clo.core.run_loop import RoleHalt as RoleHaltSignal
from clo.core.run_loop import RunConfig, optimize
from clo.models.experiment import RunStatus


from tests.test_run_loop import plugin_repo  # noqa: F401 — pytest fixture re-export


def _malformed_planner_client() -> MagicMock:
    """OpenAI client whose every agent.run yields an unparseable response."""
    response = MagicMock()
    response.value = None
    response.text = ""
    agent = MagicMock()
    agent.run = AsyncMock(return_value=response)
    client = MagicMock()
    client.as_agent.return_value = agent
    return client


class TestPlannerHaltEndToEnd:
    def test_run_loop_returns_role_halt_payload(self, plugin_repo: Path) -> None:
        ctx = PluginContext.load(plugin_repo)
        config = RunConfig(
            plugin_ctx=ctx,
            adapter=CLISubprocessAdapter(),
            run_id="run-halt-001",
        )

        with patch("clo.role_runner.get_openai_client", return_value=_malformed_planner_client()):
            result = optimize(config)

        assert result.status == RunStatus.aborted
        assert isinstance(result.halt, RoleHaltSignal)
        assert result.halt.role == "experiment_planner"
        assert result.halt.envelope.reason == "planner_malformed"

    def test_halt_does_not_consume_abandoned_slot(self, plugin_repo: Path) -> None:
        ctx = PluginContext.load(plugin_repo)
        config = RunConfig(
            plugin_ctx=ctx,
            adapter=CLISubprocessAdapter(),
            run_id="run-halt-002",
        )

        with patch("clo.role_runner.get_openai_client", return_value=_malformed_planner_client()):
            optimize(config)

        records = get_experiment_log("clo/experiments/run-halt-002", cwd=plugin_repo)
        # The chain halted before any abandoned commit was written —
        # ``max_abandoned_iterations`` is reserved for recoverable
        # quality failures only (ADR-0009).
        assert [r for r in records if r.outcome == "abandoned"] == []


class TestPlannerHaltCli:
    def test_cli_exits_code_2_with_role_halt_message(self, plugin_repo: Path) -> None:
        from clo.cli.app import app

        runner = CliRunner(mix_stderr=False)
        with patch("clo.role_runner.get_openai_client", return_value=_malformed_planner_client()):
            result = runner.invoke(
                app,
                ["optimize", "--plugin-dir", str(plugin_repo), "--run-id", "run-halt-cli-001"],
            )

        assert result.exit_code == 2
        stderr = result.stderr
        assert "role_halt" in stderr
        assert "experiment_planner" in stderr


class TestRoleHaltException:
    def test_carries_role_and_envelope(self) -> None:
        from clo.models.abandon_envelope import RoleMalformedPayload

        envelope = RoleMalformedPayload(reason="planner_malformed", last_raw_output="x")
        exc = RoleHalt("experiment_planner", envelope)
        assert exc.role == "experiment_planner"
        assert exc.envelope is envelope
        assert "experiment_planner" in str(exc)
        assert "planner_malformed" in str(exc)
