"""Malformed JSON on stdin yields a structured caller error."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import Result

from clo.cli.app import app
from tests.iteration_support import cli, error_of, start_project
from tests.plugin_support import install_plugin

COMMANDS = ["start", "history", "show"]


def _invoke(command: str, folder: Path, source: str, stdin: bytes | None = None) -> Result:
    args = [command, "--request", source, "--output", "json"]
    if command != "start":
        args += ["--project", str(folder)]
    return cli.invoke(app, args, input=stdin)


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch)
    return start_project(tmp_path)


@pytest.mark.parametrize("command", COMMANDS)
def test_a_request_on_stdin_that_is_not_json_is_invalid_request(folder: Path, command: str) -> None:
    error = error_of(_invoke(command, folder, "-", stdin=b"not json"))

    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["request"]
