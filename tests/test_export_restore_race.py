"""Readers restoring the same missing export at once all return it, exactly one complete export
results, no staging is left, and an existing export is never replaced, so an operator edit made
after the first placement survives a late reader (slice 408, R2, task 4)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from clo.core import project_store

READERS = 4
FILES = 40


def _recorded_copy(root: Path, artifact_id: str, kind: str) -> tuple[str, Path]:
    if kind == "directory":
        name = "program"
        copy = project_store.artifact_copy_path(root, artifact_id, name)
        for i in range(FILES):
            (copy / "src").mkdir(parents=True, exist_ok=True)
            (copy / "src" / f"file{i}.txt").write_text(f"content {i}\n")
    else:
        name = "program.txt"
        copy = project_store.artifact_copy_path(root, artifact_id, name)
        copy.parent.mkdir(parents=True)
        copy.write_text("recorded\n")
    return name, copy


def _tree(path: Path) -> dict[str, bytes | None]:
    if path.is_file():
        return {".": path.read_bytes()}
    return {
        str(p.relative_to(path)): p.read_bytes() if p.is_file() else None
        for p in sorted(path.rglob("*"))
    }


@pytest.mark.parametrize("artifact_id", ["initial", "0001"])
@pytest.mark.parametrize("kind", ["directory", "file"])
def test_overlapping_readers_all_get_the_one_complete_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, artifact_id: str, kind: str
) -> None:
    root = tmp_path / "project"
    name, copy = _recorded_copy(root, artifact_id, kind)
    meet = threading.Barrier(READERS)
    real_place = project_store._place

    def place_after_all_have_staged(staged: Path, final: Path) -> None:
        meet.wait(timeout=10)
        real_place(staged, final)

    monkeypatch.setattr(project_store, "_place", place_after_all_have_staged)
    results: list[Path | BaseException] = []

    def read() -> None:
        try:
            results.append(project_store.restore_export(root, artifact_id, name))
        except BaseException as e:
            results.append(e)

    threads = [threading.Thread(target=read) for _ in range(READERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    export = project_store.artifact_export_path(root, artifact_id, name)
    assert results == [export] * READERS
    assert _tree(export) == _tree(copy)
    assert [p.name for p in root.iterdir() if p.name.startswith(".staging")] == []


@pytest.mark.parametrize("kind", ["directory", "file"])
def test_a_late_reader_does_not_replace_an_export_edited_after_the_first_placement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    root = tmp_path / "project"
    name, _ = _recorded_copy(root, "initial", kind)
    export = project_store.artifact_export_path(root, "initial", name)
    staged_by_late = threading.Event()
    edited = threading.Event()
    real_place = project_store._place
    main_thread = threading.current_thread()
    late_result: list[Path | BaseException] = []

    def place(staged: Path, final: Path) -> None:
        if threading.current_thread() is not main_thread:
            staged_by_late.set()
            edited.wait(timeout=10)
        real_place(staged, final)

    monkeypatch.setattr(project_store, "_place", place)

    def late() -> None:
        try:
            late_result.append(project_store.restore_export(root, "initial", name))
        except BaseException as e:
            late_result.append(e)

    thread = threading.Thread(target=late)
    thread.start()
    assert staged_by_late.wait(timeout=10)
    assert project_store.restore_export(root, "initial", name) == export
    if kind == "file":
        export.write_text("edited by the operator\n")
    else:
        (export / "src" / "file0.txt").write_text("edited by the operator\n")
    edited.set()
    thread.join(timeout=30)

    assert late_result == [export]
    edited_file = export if kind == "file" else export / "src" / "file0.txt"
    assert edited_file.read_text() == "edited by the operator\n"
    assert [p.name for p in root.iterdir() if p.name.startswith(".staging")] == []
