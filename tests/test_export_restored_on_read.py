"""A caller never receives a missing export path: `status`, `show` and `history` re-create a
deleted export from the recorded copy, never replace an existing one, and report a missing recorded
copy as `FAILED` naming it (slice 408, R2)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.iteration_support import (
    accept,
    error_of,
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
    shutil.rmtree(folder / "exports")

    result = status(folder)

    assert result.exit_code == 0, result.stderr
    export = Path(_field(result.stdout, "initial_artifact"))
    assert export == _initial_export(folder).resolve()
    assert (export / "document.txt").read_text() == "candidate\n"
    assert (export / "src" / "extra.txt").read_text() == "extra\n"


def test_show_re_creates_a_deleted_iteration_export_before_returning_its_path(
    folder: Path, iteration: str
) -> None:
    shutil.rmtree(folder / "exports" / iteration)

    result = show(folder, iteration)

    assert result.exit_code == 0, result.stderr
    export = Path(_field(result.stdout, "artifact"))
    assert export == _iteration_export(folder, iteration).resolve()
    assert (export / "document.txt").read_text() == "candidate\n"


def test_history_re_creates_a_deleted_iteration_export_before_returning_its_path(
    folder: Path, iteration: str
) -> None:
    shutil.rmtree(folder / "exports" / iteration)

    result = history(folder)

    assert result.exit_code == 0, result.stderr
    (item,) = json.loads(result.stdout)["items"]
    export = Path(item["artifact"])
    assert (export / "document.txt").read_text() == "candidate\n"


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


def test_status_reports_a_missing_recorded_copy_as_failed_naming_it(folder: Path) -> None:
    shutil.rmtree(folder / "exports")
    shutil.rmtree(folder / "artifacts" / "initial")

    error = error_of(status(folder))

    assert error["code"] == "FAILED"
    assert str(folder / "artifacts" / "initial" / "program") in str(error["message"])
    assert not (folder / "exports").exists()


def test_show_reports_a_missing_recorded_copy_as_failed_naming_it(
    folder: Path, iteration: str
) -> None:
    shutil.rmtree(folder / "exports" / iteration)
    shutil.rmtree(folder / "artifacts" / iteration)

    error = error_of(show(folder, iteration))

    assert error["code"] == "FAILED"
    assert str(folder / "artifacts" / iteration / "candidate") in str(error["message"])
    assert not (folder / "exports" / iteration).exists()


def test_a_failure_while_re_creating_an_export_is_failed_and_leaves_no_partial_export(
    folder: Path, iteration: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.rmtree(folder / "exports" / iteration)
    before = sorted(p.name for p in folder.iterdir())
    real_copyfile = shutil.copyfile
    copied: list[str] = []

    def fail_on_the_second_file(source: str, destination: str, **kwargs: bool) -> str:
        copied.append(source)
        if len(copied) == 2:
            raise OSError("disk full")
        return real_copyfile(source, destination, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", fail_on_the_second_file)

    error = error_of(show(folder, iteration))

    assert error["code"] == "FAILED"
    assert "disk full" in str(error["message"])
    assert len(copied) == 2
    assert not (folder / "exports" / iteration / "candidate").exists()
    assert sorted(p.name for p in folder.iterdir()) == before
    assert (folder / "artifacts" / iteration / "candidate" / "document.txt").is_file()
