"""The Role-runner halt exception (ADR-0009): :class:`clo.core.role_spec.RoleHalt`.

The end-to-end and CLI halt tests went with the workflow loop; the conversation loop's halts are
tested through the stub gateway.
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


class TestRoleHaltException:
    def test_carries_role_and_envelope(self) -> None:
        from clo.models.abandon_envelope import RoleMalformedPayload

        envelope = RoleMalformedPayload(reason="planner_malformed", last_raw_output="x")
        exc = RoleHalt("experiment_planner", envelope)
        assert exc.role == "experiment_planner"
        assert exc.envelope is envelope
        assert "experiment_planner" in str(exc)
        assert "planner_malformed" in str(exc)
