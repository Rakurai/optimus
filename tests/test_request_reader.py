"""A request that cannot be read is a caller `INVALID_REQUEST` with the real cause and no traceback,
for `start`, `history` and `show`, from a file or from stdin (slice 402, R1)."""

from __future__ import annotations

import os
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


def _assert_refused(result: Result, cause: str) -> None:
    error = error_of(result)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["request"]
    assert cause in str(error["message"]).lower()


@pytest.mark.parametrize("command", COMMANDS)
def test_a_request_file_that_is_binary_is_invalid_request_naming_the_encoding(
    folder: Path, tmp_path: Path, command: str
) -> None:
    request = tmp_path / "binary.json"
    request.write_bytes(b"\xff\xfe\x00bad")

    _assert_refused(_invoke(command, folder, str(request)), "utf-8")


@pytest.mark.parametrize("command", COMMANDS)
def test_a_request_on_stdin_that_is_binary_is_invalid_request_naming_the_encoding(
    folder: Path, command: str
) -> None:
    _assert_refused(_invoke(command, folder, "-", stdin=b"\xff\xfe\x00bad"), "utf-8")


@pytest.mark.parametrize("command", COMMANDS)
def test_a_request_on_stdin_that_is_not_json_is_invalid_request(
    folder: Path, command: str
) -> None:
    error = error_of(_invoke(command, folder, "-", stdin=b"not json"))

    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["request"]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_request_path_that_is_missing_names_the_path(
    folder: Path, tmp_path: Path, command: str
) -> None:
    missing = tmp_path / "missing.json"

    error = error_of(_invoke(command, folder, str(missing)))

    assert error["code"] == "INVALID_REQUEST"
    assert str(missing) in str(error["message"])


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads files whatever their mode")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_request_file_that_is_unreadable_is_invalid_request_naming_the_path(
    folder: Path, tmp_path: Path, command: str
) -> None:
    request = tmp_path / "locked.json"
    request.write_text("{}")
    request.chmod(0)

    error = error_of(_invoke(command, folder, str(request)))

    assert error["code"] == "INVALID_REQUEST"
    assert str(request) in str(error["message"])


def test_a_binary_start_request_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_plugin(tmp_path / "site", monkeypatch)
    request = tmp_path / "binary.json"
    request.write_bytes(b"\xff\xfe\x00bad")

    error_of(_invoke("start", tmp_path / "poster", str(request)))

    assert not (tmp_path / "poster").exists()
