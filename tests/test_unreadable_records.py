"""Every unreadable record is a caller `FAILED` naming the file, never a traceback (slice 395, R6),
and a stored artifact name cannot lead a reader outside the project folder."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.iteration_support import (
    accept,
    card_file,
    error_of,
    history,
    show,
    start_project,
    status,
)
from tests.plugin_support import install_plugin


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch)
    return start_project(tmp_path)


def test_show_reports_a_binary_card_as_failed_naming_the_card(folder: Path) -> None:
    iteration = accept(folder)
    card_file(folder, iteration).write_bytes(b"\xff\xfe\x00bad")

    error = error_of(show(folder, iteration))

    assert error["code"] == "FAILED"
    assert str(card_file(folder, iteration)) in str(error["message"])


def test_history_reports_a_binary_card_as_failed_naming_the_card(folder: Path) -> None:
    iteration = accept(folder)
    card_file(folder, iteration).write_bytes(b"\xff\xfe\x00bad")

    error = error_of(history(folder))

    assert error["code"] == "FAILED"
    assert str(card_file(folder, iteration)) in str(error["message"])


def test_status_reports_a_binary_root_record_as_failed_naming_the_file(folder: Path) -> None:
    (folder / "project.json").write_bytes(b"\xff\xfe\x00bad")

    error = error_of(status(folder))

    assert error["code"] == "FAILED"
    assert str(folder / "project.json") in str(error["message"])


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_history_reports_an_unreadable_iterations_directory_as_failed_naming_it(
    folder: Path,
) -> None:
    accept(folder)
    directory = folder / "iterations"
    directory.chmod(0o000)
    try:
        error = error_of(history(folder))
    finally:
        directory.chmod(0o755)

    assert error["code"] == "FAILED"
    assert str(directory) in str(error["message"])


@pytest.mark.parametrize("name", ["../../../../etc/hosts", "/etc/hosts", "a/b", "..", "."])
def test_show_refuses_a_card_whose_artifact_name_is_not_a_single_component(
    folder: Path, name: str
) -> None:
    iteration = accept(folder)
    path = card_file(folder, iteration)
    card = json.loads(path.read_text())
    card["artifact"] = name
    path.write_text(json.dumps(card))

    error = error_of(show(folder, iteration))

    assert error["code"] == "FAILED"
    assert str(path) in str(error["message"])
