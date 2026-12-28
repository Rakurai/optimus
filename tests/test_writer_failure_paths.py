"""Failure paths of the store writer, each with a real cause and no leftovers (slice 395)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from clo.core import iteration_store, project_store
from tests.iteration_support import (
    accept,
    card_file,
    make_candidate,
    record_candidate,
    start_project,
)
from tests.plugin_support import install_plugin


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch)
    return start_project(tmp_path)


def _files(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def test_a_failed_atomic_write_keeps_the_old_file_and_removes_the_temporary_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "record.json"
    target.write_text("old")

    def refuse(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)

    with pytest.raises(project_store.RecordWriteError, match="disk full"):
        project_store.write_atomic(target, "new")

    assert target.read_text() == "old"
    assert _files(tmp_path) == {"record.json"}


def test_a_candidate_that_does_not_exist_is_refused_and_writes_nothing(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder)
    before = _files(folder)

    with pytest.raises(iteration_store.ArtifactCopyError, match="not an existing"):
        record_candidate(folder, iteration, tmp_path / "missing")

    assert _files(folder) == before


@pytest.mark.parametrize("where", ["folder", "inside", "parent"])
def test_a_candidate_that_overlaps_the_project_folder_is_refused_and_writes_nothing(
    folder: Path, where: str
) -> None:
    iteration = accept(folder)
    candidate = {
        "folder": folder,
        "inside": folder / "exports",
        "parent": folder.parent,
    }[where]
    candidate.mkdir(exist_ok=True)
    before = _files(folder)

    with pytest.raises(iteration_store.ArtifactCopyError, match="project folder"):
        record_candidate(folder, iteration, candidate)

    assert _files(folder) == before
    assert json.loads(card_file(folder, iteration).read_text())["artifact"] is None


def test_exporting_an_iteration_without_an_artifact_is_refused_and_writes_nothing(
    folder: Path,
) -> None:
    iteration = accept(folder)
    before = _files(folder)

    with pytest.raises(iteration_store.ArtifactCopyError, match="no recorded artifact"):
        iteration_store.export_artifact(folder, iteration)

    assert _files(folder) == before


def test_exporting_when_the_recorded_copy_is_missing_is_refused_and_writes_nothing(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder)
    export = record_candidate(folder, iteration, make_candidate(tmp_path / "cand"))
    for path in sorted((folder / "artifacts" / iteration).rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    for path in sorted((folder / "exports" / iteration).rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    assert not export.exists()
    before = _files(folder)

    with pytest.raises(iteration_store.ArtifactCopyError, match="recorded copy"):
        iteration_store.export_artifact(folder, iteration)

    assert _files(folder) == before


def test_a_placement_failure_names_the_destination_and_leaves_no_trace(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder)
    staged = tmp_path / "staged"
    staged.mkdir()
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where a directory must be")

    with pytest.raises(iteration_store.ArtifactCopyError, match="Cannot place"):
        iteration_store._place(staged, blocker / "final")

    assert blocker.read_text() == "a file where a directory must be"
    assert staged.is_dir()
    assert json.loads(card_file(folder, iteration).read_text())["id"] == iteration


def test_a_staging_directory_left_by_an_interrupted_write_is_ignored_by_readers_and_writers(
    folder: Path, tmp_path: Path
) -> None:
    from tests.iteration_support import history, show

    first = accept(folder, 0)
    stale = folder / ".staging-0123456789abcdef"
    (stale / "copy" / "cand").mkdir(parents=True)
    (stale / "copy" / "cand" / "half.txt").write_text("half")

    assert show(folder, first).exit_code == 0
    assert history(folder).exit_code == 0

    second = accept(folder, 1)
    export = record_candidate(folder, second, make_candidate(tmp_path / "cand"))

    assert second == "i2"
    assert export.is_dir()
    assert (stale / "copy" / "cand" / "half.txt").read_text() == "half"
    assert [p.name for p in folder.iterdir() if p.name.startswith(".staging-")] == [stale.name]
