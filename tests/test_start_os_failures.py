"""An OS-level failure at the destination is a caller `Error` on field `folder` with the real cause
and no traceback, and `start` leaves nothing behind: directories it created are removed and
pre-existing ones are untouched (slice 402, R2)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import Result

from clo.cli.app import app
from tests.iteration_support import cli, error_of
from tests.plugin_support import PLUGIN_ID, install_plugin

READ_ONLY = 0o555
NOT_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")


@pytest.fixture(autouse=True)
def _plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_plugin(tmp_path / "site", monkeypatch)


def _start(tmp_path: Path, folder: Path, initial_artifact: Path | None = None) -> Result:
    request: dict[str, str] = {"folder": str(folder), "name": "poster", "plugin": PLUGIN_ID}
    if initial_artifact is not None:
        request["initial_artifact"] = str(initial_artifact)
    path = tmp_path / "start-request.json"
    path.write_text(json.dumps(request))
    return cli.invoke(app, ["start", "--request", str(path), "--output", "json"])


@contextmanager
def _mode(path: Path, mode: int) -> Iterator[None]:
    original = path.stat().st_mode & 0o777
    path.chmod(mode)
    try:
        yield
    finally:
        path.chmod(original)


def _assert_refused_on_folder(result: Result, cause: str) -> None:
    error = error_of(result)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["folder"]
    assert cause in str(error["message"])


def test_a_destination_whose_parent_is_a_regular_file_is_refused_and_the_file_is_untouched(
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where a directory must be")

    _assert_refused_on_folder(_start(tmp_path, blocker / "poster"), "Not a directory")

    assert blocker.read_text() == "a file where a directory must be"


@NOT_ROOT
def test_a_destination_in_a_read_only_parent_is_refused_and_the_parent_is_unchanged(
    tmp_path: Path,
) -> None:
    parent = tmp_path / "parent"
    parent.mkdir()

    with _mode(parent, READ_ONLY):
        result = _start(tmp_path, parent / "poster")

    _assert_refused_on_folder(result, "Permission denied")
    assert list(parent.iterdir()) == []


@NOT_ROOT
def test_an_existing_destination_that_cannot_be_read_is_refused_and_is_left_as_it_was(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "poster"
    folder.mkdir()

    with _mode(folder, 0o000):
        result = _start(tmp_path, folder)
        mode = folder.stat().st_mode & 0o777

    _assert_refused_on_folder(result, "Permission denied")
    assert mode == 0o000
    assert list(folder.iterdir()) == []


@NOT_ROOT
def test_an_empty_destination_that_cannot_be_written_is_refused_and_left_empty(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "poster"
    folder.mkdir()

    with _mode(folder, READ_ONLY):
        result = _start(tmp_path, folder)
        mode = folder.stat().st_mode & 0o777

    _assert_refused_on_folder(result, "Permission denied")
    assert mode == READ_ONLY
    assert list(folder.iterdir()) == []


@pytest.fixture
def failing_record_write(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_src: object, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)


@pytest.mark.usefixtures("failing_record_write")
@pytest.mark.parametrize("with_artifact", [False, True], ids=["empty-start", "initial-artifact"])
@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_a_root_record_that_cannot_be_written_is_refused_and_leaves_nothing_behind(
    tmp_path: Path, pre_existing_empty: bool, with_artifact: bool
) -> None:
    folder = tmp_path / "poster"
    if pre_existing_empty:
        folder.mkdir()
    artifact = tmp_path / "original" / "document.txt"
    artifact.parent.mkdir()
    artifact.write_text("original\n")

    result = _start(tmp_path, folder, artifact if with_artifact else None)

    _assert_refused_on_folder(result, "disk full")
    assert (list(folder.iterdir()) == []) if pre_existing_empty else not folder.exists()


@pytest.mark.usefixtures("failing_record_write")
def test_parent_directories_start_created_are_removed_when_it_fails(tmp_path: Path) -> None:
    existing = tmp_path / "existing"
    existing.mkdir()
    (existing / "keep.txt").write_text("keep\n")

    _assert_refused_on_folder(_start(tmp_path, existing / "made" / "deeper" / "poster"), "disk full")
    _assert_refused_on_folder(_start(tmp_path, tmp_path / "new" / "deeper" / "poster"), "disk full")

    assert sorted(p.name for p in existing.iterdir()) == ["keep.txt"]
    assert (existing / "keep.txt").read_text() == "keep\n"
    assert not (tmp_path / "new").exists()
