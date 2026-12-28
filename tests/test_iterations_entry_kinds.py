"""A regular file where the `iterations/` directory belongs is a failed read naming `iterations`,
while a project with no `iterations` entry has an empty history (slice 408, R3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.iteration_support import error_of, history, show, start_project
from tests.plugin_support import install_plugin


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch)
    return start_project(tmp_path)


def test_history_without_an_iterations_entry_is_an_empty_first_page(folder: Path) -> None:
    assert not (folder / "iterations").exists()

    result = history(folder)

    assert result.exit_code == 0, result.stderr
    assert json.loads(result.stdout)["items"] == []
    assert json.loads(result.stdout)["next_page"] is None


def test_show_without_an_iterations_entry_is_not_found(folder: Path) -> None:
    assert error_of(show(folder, "i1"))["code"] == "NOT_FOUND"


def test_history_reports_a_regular_file_named_iterations_as_failed_naming_it(
    folder: Path,
) -> None:
    (folder / "iterations").write_text("not a directory\n")

    error = error_of(history(folder))

    assert error["code"] == "FAILED"
    assert str(folder / "iterations") in str(error["message"])


def test_show_reports_a_regular_file_named_iterations_as_failed_naming_it(folder: Path) -> None:
    (folder / "iterations").write_text("not a directory\n")

    error = error_of(show(folder, "i1"))

    assert error["code"] == "FAILED"
    assert str(folder / "iterations") in str(error["message"])
