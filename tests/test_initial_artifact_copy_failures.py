"""A copy that fails after validation is a caller error on ``initial_artifact`` and leaves nothing
behind; symlinks in the source are dereferenced; ``import_paths`` entries ``"."`` and ``""`` take
the whole directory (slice 390 corrective task; R1, R2, R5)."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.test_initial_artifact import (
    _assert_refused_naming_initial_artifact,
    _install,
    _make_program,
    _record_copy,
    _start,
    _started,
    _tree,
)


def _symlink_to_itself(source: Path) -> None:
    (source / "loop").symlink_to(source)


def _dangling_symlink(source: Path) -> None:
    (source / "dangling").symlink_to(source / "nothing-here")


def _unreadable_file(source: Path) -> None:
    (source / "locked.txt").write_text("secret\n")
    (source / "locked.txt").chmod(0)


Breaker = Callable[[Path], None]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads files whatever their mode")
@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
@pytest.mark.parametrize(
    ("breaker", "cause"),
    [
        pytest.param(_symlink_to_itself, "loop", id="symlink-to-itself"),
        pytest.param(_dangling_symlink, "dangling", id="dangling-symlink"),
        pytest.param(_unreadable_file, "locked.txt", id="unreadable-file"),
    ],
)
def test_a_copy_that_fails_is_a_caller_error_and_leaves_nothing_behind(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    breaker: Breaker,
    cause: str,
    pre_existing_empty: bool,
) -> None:
    _install(tmp_path, monkeypatch, "program", None)
    original = _make_program(tmp_path / "original" / "program")
    breaker(original)
    folder = tmp_path / "poster"
    if pre_existing_empty:
        folder.mkdir()

    refused = _start(tmp_path, folder, original)
    locked = original / "locked.txt"
    if locked.exists():
        locked.chmod(0o644)

    _assert_refused_naming_initial_artifact(refused, folder, cause)
    if pre_existing_empty:
        assert folder.is_dir() and list(folder.iterdir()) == []
    else:
        assert not os.path.lexists(folder)


def test_a_symlink_to_an_external_file_is_copied_as_a_regular_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", None)
    outside = tmp_path / "outside.txt"
    outside.write_text("external content\n")
    original = _make_program(tmp_path / "original" / "program")
    (original / "link.txt").symlink_to(outside)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, original)

    export = Path(str(project["initial_artifact"]))
    for copied in (export / "link.txt", _record_copy(folder, export) / "link.txt"):
        assert not copied.is_symlink()
        assert stat.S_ISREG(copied.lstat().st_mode)
        assert copied.read_text() == "external content\n"


def test_a_symlink_to_an_external_directory_inside_an_import_path_subdirectory_is_dereferenced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", ("src",))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "extra.txt").write_text("external content\n")
    original = _make_program(tmp_path / "original" / "program")
    (original / "src" / "ext").symlink_to(outside)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, original)

    export = Path(str(project["initial_artifact"]))
    for root in (export, _record_copy(folder, export)):
        assert not (root / "src" / "ext").is_symlink()
        assert (root / "src" / "ext" / "extra.txt").read_text() == "external content\n"
        assert not any(p.is_symlink() for p in root.rglob("*"))


@pytest.mark.parametrize("entry", [".", ""])
def test_an_import_path_naming_the_directory_itself_takes_the_whole_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    _install(tmp_path, monkeypatch, "program", (entry,))
    original = _make_program(tmp_path / "original" / "program")
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, original)

    export = Path(str(project["initial_artifact"]))
    expected = _tree(original)
    assert _tree(export) == expected
    assert _tree(_record_copy(folder, export)) == expected
