"""``clo run`` is the only way to execute and observe an artifact: ``clo evaluate`` is gone (O4).

The cases read the command surface the way a caller does, and prove that what the baseline loop
and the other commands still share with the removed command is untouched.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import typer.main
from typer.testing import CliRunner

import clo.cli  # noqa: F401  (registers the commands)
from clo.adapters.base_adapter import PlatformFailure, platform_call
from clo.cli.app import app
from clo.core.secrets import check_declarations, resolve_environments
from clo.models.manifest import Manifest
from tests.plugin_support import RecordingPlugin, make_project, ref

cli = CliRunner(mix_stderr=False)

REMAINING = {
    "history",
    "init",
    "integrate",
    "optimize",
    "run",
    "scaffold",
    "scaffold-check",
    "show",
    "start",
    "status",
}


class TestTheCommandIsGone:
    def test_the_registered_commands_are_the_remaining_ones(self) -> None:
        assert set(typer.main.get_command(app).commands) == REMAINING  # type: ignore[attr-defined]

    def test_help_does_not_list_it(self) -> None:
        done = cli.invoke(app, ["--help"])

        assert done.exit_code == 0
        assert not any(line.strip(" │").startswith("evaluate") for line in done.stdout.splitlines())
        assert any(line.strip(" │").startswith("run") for line in done.stdout.splitlines())

    def test_running_it_is_an_unknown_command_error_and_touches_nothing(
        self, tmp_path: Path
    ) -> None:
        project = make_project(tmp_path, ref(RecordingPlugin))

        done = cli.invoke(app, ["evaluate", "--plugin-dir", str(project), "--output", "json"])

        assert done.exit_code == 2  # noqa: PLR2004
        assert "No such command" in done.stderr
        assert done.stdout == ""
        assert not (project / "clo" / "output").exists()

    def test_its_command_module_does_not_exist(self) -> None:
        assert importlib.util.find_spec("clo.cli.evaluate_cmd") is None


class TestTheStandaloneRunIdHandOffIsGone:
    """Only ``clo evaluate`` ever passed an operator-chosen run ID to a runner."""

    def test_a_manifest_no_longer_has_the_declaration(self) -> None:
        manifest = Manifest.model_validate(
            {"id": "p", "name": "p", "secrets": {"standalone_run_id": "RUN_ID"}}
        )

        assert not hasattr(manifest.secrets, "standalone_run_id")

    def test_the_runner_environment_never_carries_a_run_id_variable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RUN_ID", "operator-chosen")
        monkeypatch.setenv("RUNNER_KEY", "value")
        manifest = Manifest.model_validate(
            {
                "id": "p",
                "name": "p",
                "secrets": {"required": ["RUNNER_KEY"], "standalone_run_id": "RUN_ID"},
            }
        )

        environments = resolve_environments(manifest)  # type: ignore[call-arg]

        assert environments.runner == {"RUNNER_KEY": "value"}


class TestSharedCodeTheLoopStillNeedsIsUntouched:
    """Written to pass before and after: each is used by ``optimize``, ``start`` or
    ``scaffold-check`` and must survive the removal."""

    def test_platform_call_reduces_a_foreign_exception_and_passes_a_platform_failure(self) -> None:
        def broken() -> None:
            raise RuntimeError("secret detail")

        with pytest.raises(PlatformFailure, match="RuntimeError") as caught:
            platform_call(PlatformFailure, "runner", broken)

        assert "secret detail" not in caught.value.message

    def test_declarations_are_still_checked_for_a_manifest_with_no_conflict(self) -> None:
        check_declarations(Manifest.model_validate({"id": "p", "name": "p"}))
