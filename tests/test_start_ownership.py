"""A failed `start` registers a path for recursive removal only after it has created that path: a
copy or export location that someone else made while the call ran is theirs, and survives."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from click.testing import Result

from clo.cli.app import app
from clo.core import project_store
from tests.iteration_support import cli, error_of
from tests.plugin_support import PLUGIN_ID, install_plugin

THEIRS = "theirs.txt"


@pytest.fixture(autouse=True)
def _plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_plugin(tmp_path / "site", monkeypatch, artifact="program", import_paths=None)


@pytest.fixture
def directory_artifact(tmp_path: Path) -> Path:
    program = tmp_path / "original" / "program"
    (program / "src").mkdir(parents=True)
    (program / "main.py").write_text("print('main')\n")
    return program


@pytest.fixture
def file_artifact(tmp_path: Path) -> Path:
    program = tmp_path / "original-file" / "program"
    program.parent.mkdir()
    program.write_text("print('main')\n")
    return program


def _start(tmp_path: Path, folder: Path, initial_artifact: Path) -> Result:
    path = tmp_path / "start-request.json"
    path.write_text(
        json.dumps(
            {
                "folder": str(folder),
                "name": "poster",
                "plugin": PLUGIN_ID,
                "initial_artifact": str(initial_artifact),
            }
        )
    )
    return cli.invoke(app, ["start", "--request", str(path), "--output", "json"])


def _someone_else_makes(location: Path, as_directory: bool) -> None:
    location.parent.mkdir(parents=True, exist_ok=True)
    if as_directory:
        location.mkdir()
        (location / THEIRS).write_text("made by someone else\n")
    else:
        location.write_text("made by someone else\n")


def _survives(location: Path, as_directory: bool) -> None:
    if as_directory:
        assert (location / THEIRS).read_text() == "made by someone else\n"
        assert [p.name for p in location.iterdir()] == [THEIRS]
    else:
        assert location.read_text() == "made by someone else\n"


@pytest.mark.parametrize("kind", ["directory", "file"])
@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_an_export_location_made_during_the_copy_survives_a_failing_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    directory_artifact: Path,
    file_artifact: Path,
    kind: str,
    pre_existing_empty: bool,
) -> None:
    folder = tmp_path / "poster"
    if pre_existing_empty:
        folder.mkdir()
    artifact = directory_artifact if kind == "directory" else file_artifact
    export = folder / "exports" / "initial" / "program"
    real_copy = project_store.copy_source
    calls: list[Path] = []

    def copy_then_let_someone_else_take_the_export(
        source: Path, destination: Path, entries: object
    ) -> None:
        calls.append(destination)
        real_copy(source, destination, entries)  # type: ignore[arg-type]
        if len(calls) == 1:
            _someone_else_makes(export, as_directory=kind == "directory")

    monkeypatch.setattr(project_store, "copy_source", copy_then_let_someone_else_take_the_export)

    error = error_of(_start(tmp_path, folder, artifact))

    assert error["code"] == "INVALID_REQUEST"
    assert len(calls) == 1
    _survives(export, as_directory=kind == "directory")
    assert not (folder / "artifacts").exists()
    assert not (folder / project_store.RECORD_FILE).exists()
    assert not (folder / project_store.WATCH_FILE).exists()


@pytest.mark.parametrize("kind", ["directory", "file"])
@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_a_recorded_copy_location_made_before_the_copy_survives_a_failing_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    directory_artifact: Path,
    file_artifact: Path,
    kind: str,
    pre_existing_empty: bool,
) -> None:
    folder = tmp_path / "poster"
    if pre_existing_empty:
        folder.mkdir()
    artifact = directory_artifact if kind == "directory" else file_artifact
    copy = folder / "artifacts" / "initial" / "program"
    real_copy_initial: Callable[..., None] = project_store._copy_initial

    def let_someone_else_take_the_copy_then_copy(*args: object) -> None:
        _someone_else_makes(copy, as_directory=kind == "directory")
        real_copy_initial(*args)

    monkeypatch.setattr(project_store, "_copy_initial", let_someone_else_take_the_copy_then_copy)

    error = error_of(_start(tmp_path, folder, artifact))

    assert error["code"] == "INVALID_REQUEST"
    _survives(copy, as_directory=kind == "directory")
    assert not (folder / "exports").exists()
    assert not (folder / project_store.RECORD_FILE).exists()
    assert not (folder / project_store.WATCH_FILE).exists()
