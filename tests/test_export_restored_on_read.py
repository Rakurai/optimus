"""Restore deleted exports while preserving operator edits."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.iteration_support import (
    accept,
    history,
    make_candidate,
    record_candidate,
    show,
    start_project,
    status,
)
from tests.plugin_support import install_plugin


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch, artifact="program", import_paths=None)
    return start_project(tmp_path, make_candidate(tmp_path / "original" / "program"))


@pytest.fixture
def iteration(folder: Path, tmp_path: Path) -> str:
    number = accept(folder)
    record_candidate(folder, number, make_candidate(tmp_path / "candidate"))
    return number


def _initial_export(folder: Path) -> Path:
    return folder / "exports" / "initial" / "program"


def _iteration_export(folder: Path, iteration: str) -> Path:
    return folder / "exports" / iteration / "candidate"


def _field(stdout: str, key: str) -> str:
    return str(json.loads(stdout)[key])


def test_status_re_creates_a_deleted_initial_export_before_returning_its_path(
    folder: Path,
) -> None:
    initial = _initial_export(folder)
    (initial / "document.txt").write_text("operator edit")
    shutil.rmtree(initial)

    result = status(folder)

    assert result.exit_code == 0, result.stderr
    assert json.loads(result.stdout)["branches"][0]["current"] is None
    export = Path(_field(result.stdout, "initial_artifact"))
    assert export == _initial_export(folder).resolve()
    assert (export / "document.txt").read_text() == "candidate\n"
    assert (export / "src" / "extra.txt").read_text() == "extra\n"


def test_an_edited_export_is_never_replaced_by_a_read(folder: Path, iteration: str) -> None:
    initial = _initial_export(folder)
    iterated = _iteration_export(folder, iteration)
    (initial / "document.txt").write_text("edited by the operator\n")
    (iterated / "added-by-operator.txt").write_text("new file\n")
    (iterated / "document.txt").unlink()

    assert status(folder).exit_code == 0
    assert show(folder, iteration).exit_code == 0
    assert history(folder).exit_code == 0

    assert (initial / "document.txt").read_text() == "edited by the operator\n"
    assert (iterated / "added-by-operator.txt").read_text() == "new file\n"
    assert not (iterated / "document.txt").exists()
