from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from clo.mcp_server.server import (
    get_experiment_history,
    get_experiment_details,
    get_run_state,
    get_lessons,
)


class TestMCPTools:
    @patch("clo.mcp_server.server.subprocess.run")
    def test_get_experiment_history(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0, stdout='[{"experiment_id": "exp-001"}]', stderr=""
        )
        result = get_experiment_history(plugin_dir="/tmp/test")
        assert "exp-001" in result
        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]
        assert "history" in cmd
        assert "--output" in cmd
        assert "json" in cmd

    @patch("clo.mcp_server.server.subprocess.run")
    def test_get_experiment_details(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0, stdout='{"experiment_id": "exp-001", "diff": "..."}', stderr=""
        )
        result = get_experiment_details("exp-001", plugin_dir="/tmp/test")
        assert "exp-001" in result

    @patch("clo.mcp_server.server.subprocess.run")
    def test_get_run_state(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0, stdout='{"run_id": "run-001", "status": "running"}', stderr=""
        )
        result = get_run_state(plugin_dir="/tmp/test")
        assert "run-001" in result

    @patch("clo.mcp_server.server.subprocess.run")
    def test_get_lessons(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0, stdout='{"lessons": "...", "failed_directions": ""}', stderr=""
        )
        result = get_lessons(plugin_dir="/tmp/test")
        assert "lessons" in result

    @patch("clo.mcp_server.server.subprocess.run")
    def test_error_handling(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=1, stdout="", stderr="No experiments found"
        )
        with pytest.raises(RuntimeError, match="clo command failed"):
            get_experiment_history(plugin_dir="/tmp/test")
