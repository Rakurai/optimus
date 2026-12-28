"""A failed `start` removes exactly what that call created: a file that appears in the destination
while the call runs, or that an operator made there independently, survives, and the call's own
files and directories are all gone (slice 408, R1)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from click.testing import Result

from clo.cli.app import app
from clo.core import project_store
from tests.iteration_support import cli, error_of
from tests.plugin_support import PLUGIN_ID, install_plugin

UNRELATED = "unrelated.txt"


@pytest.fixture(autouse=True)
def _plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_plugin(tmp_path / "site", monkeypatch, artifact="program", import_paths=None)


@pytest.fixture
def original(tmp_path: Path) -> Path:
    program = tmp_path / "original" / "program"
    (program / "src").mkdir(parents=True)
    (program / "main.py").write_text("print('main')\n")
    (program / "src" / "extra.py").write_text("print('extra')\n")
    return program


def _start(tmp_path: Path, folder: Path, initial_artifact: Path | None) -> Result:
    request: dict[str, str] = {"folder": str(folder), "name": "poster", "plugin": PLUGIN_ID}
    if initial_artifact is not None:
        request["initial_artifact"] = str(initial_artifact)
    path = tmp_path / "start-request.json"
    path.write_text(json.dumps(request))
    return cli.invoke(app, ["start", "--request", str(path), "--output", "json"])


def _names(folder: Path) -> list[str]:
    assert folder.is_dir(), f"{folder} was removed"
    return sorted(p.name for p in folder.iterdir())


def _independent_file_appears_in(folder: Path) -> None:
    (folder / UNRELATED).write_text("made by someone else\n")


@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_a_file_that_appears_during_the_copy_survives_a_failing_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    original: Path,
    pre_existing_empty: bool,
) -> None:
    folder = tmp_path / "poster"
    if pre_existing_empty:
        folder.mkdir()
    real_copy = project_store.copy_source
    calls: list[Path] = []

    def copy_then_fail_on_the_export(source: Path, destination: Path, entries: object) -> None:
        calls.append(destination)
        real_copy(source, destination, entries)  # type: ignore[arg-type]
        if len(calls) == 1:
            _independent_file_appears_in(folder)
        else:
            raise OSError("disk full")

    monkeypatch.setattr(project_store, "copy_source", copy_then_fail_on_the_export)

    error = error_of(_start(tmp_path, folder, original))

    assert error["code"] == "INVALID_REQUEST"
    assert "disk full" in str(error["message"])
    assert _names(folder) == [UNRELATED]
    assert (folder / UNRELATED).read_text() == "made by someone else\n"


@pytest.mark.parametrize("with_artifact", [False, True], ids=["empty-start", "initial-artifact"])
@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_a_file_that_appears_before_the_record_is_written_survives_a_failing_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    original: Path,
    pre_existing_empty: bool,
    with_artifact: bool,
) -> None:
    folder = tmp_path / "poster"
    if pre_existing_empty:
        folder.mkdir()

    def refuse_after_someone_else_writes(_src: object, _dst: object) -> None:
        _independent_file_appears_in(folder)
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse_after_someone_else_writes)

    error = error_of(_start(tmp_path, folder, original if with_artifact else None))

    assert error["code"] == "INVALID_REQUEST"
    assert "disk full" in str(error["message"])
    assert _names(folder) == [UNRELATED]


@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_a_failing_start_removes_every_file_and_directory_it_made_after_a_partial_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    original: Path,
    pre_existing_empty: bool,
) -> None:
    folder = tmp_path / "new" / "poster"
    if pre_existing_empty:
        folder = tmp_path / "poster"
        folder.mkdir()
    real_copyfile = shutil.copyfile
    copied: list[object] = []

    def fail_on_the_second_file(source: str, destination: str, **kwargs: bool) -> str:
        copied.append(source)
        if len(copied) == 2:
            raise OSError("disk full")
        return real_copyfile(source, destination, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", fail_on_the_second_file)

    error = error_of(_start(tmp_path, folder, original))

    assert error["code"] == "INVALID_REQUEST"
    assert "disk full" in str(error["message"])
    assert len(copied) == 2
    if pre_existing_empty:
        assert folder.is_dir() and _names(folder) == []
    else:
        assert not (tmp_path / "new").exists()
