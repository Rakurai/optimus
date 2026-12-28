"""Imported symlinks preserve content independently of their original targets."""

from __future__ import annotations

import stat
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from tests.test_initial_artifact import (
    _install,
    _make_program,
    _started,
    _tree,
)

Scenario = tuple[Path, Path, Sequence[str] | None, str]


def _external_file(tmp_path: Path) -> Path:
    path = tmp_path / "elsewhere" / "target.txt"
    path.parent.mkdir()
    path.write_text("external content\n")
    return path


def _external_directory(tmp_path: Path) -> Path:
    path = tmp_path / "elsewhere" / "target-dir"
    (path / "deep").mkdir(parents=True)
    (path / "one.txt").write_text("one\n")
    (path / "deep" / "two.txt").write_text("two\n")
    return path


def _snapshot(root: Path) -> dict[str, bytes | None]:
    return {".": root.read_bytes()} if root.is_file() else _tree(root)


def _assert_regular_everywhere(root: Path) -> None:
    for path in (root, *root.rglob("*")):
        assert not path.is_symlink(), path
        mode = path.lstat().st_mode
        assert stat.S_ISREG(mode) or stat.S_ISDIR(mode), path


def _supplied_file_link(tmp_path: Path) -> Scenario:
    target = _external_file(tmp_path)
    given = tmp_path / "original" / "given.txt"
    given.parent.mkdir()
    given.symlink_to(target)
    return given, target, None, "given.txt"


def _supplied_directory_link(tmp_path: Path) -> Scenario:
    target = _external_directory(tmp_path)
    given = tmp_path / "original" / "given"
    given.parent.mkdir()
    given.symlink_to(target, target_is_directory=True)
    return given, target / "one.txt", None, "given"


def _nested_file_link(tmp_path: Path) -> Scenario:
    target = _external_file(tmp_path)
    program = _make_program(tmp_path / "original" / "program")
    (program / "link.txt").symlink_to(target)
    return program, target, None, "program"


def _nested_directory_link(tmp_path: Path) -> Scenario:
    target = _external_directory(tmp_path)
    program = _make_program(tmp_path / "original" / "program")
    (program / "src" / "ext").symlink_to(target, target_is_directory=True)
    return program, target / "one.txt", ("src",), "program"


def _entry_file_link(tmp_path: Path) -> Scenario:
    target = _external_file(tmp_path)
    program = _make_program(tmp_path / "original" / "program")
    (program / "link.txt").symlink_to(target)
    return program, target, ("link.txt",), "program"


def _entry_directory_link(tmp_path: Path) -> Scenario:
    target = _external_directory(tmp_path)
    program = _make_program(tmp_path / "original" / "program")
    (program / "ext").symlink_to(target, target_is_directory=True)
    return program, target / "one.txt", ("ext",), "program"


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(_supplied_file_link, id="supplied-file"),
        pytest.param(_supplied_directory_link, id="supplied-directory"),
        pytest.param(_nested_file_link, id="nested-file"),
        pytest.param(_nested_directory_link, id="nested-directory"),
        pytest.param(_entry_file_link, id="import-path-file"),
        pytest.param(_entry_directory_link, id="import-path-directory"),
    ],
)
def test_every_symlink_is_copied_as_regular_content_that_the_original_no_longer_affects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Callable[[Path], Scenario],
) -> None:
    supplied, target_file, import_paths, artifact = scenario(tmp_path)
    original_content = target_file.read_bytes()
    _install(tmp_path, monkeypatch, artifact, import_paths)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, supplied)

    export = Path(str(project["initial_artifact"]))
    copy = folder / "artifacts" / "initial" / export.name
    before = _snapshot(copy)
    _assert_regular_everywhere(export)
    _assert_regular_everywhere(copy)
    assert _snapshot(export) == before
    assert original_content in before.values()
    target_file.write_text("changed after start\n")
    assert _snapshot(copy) == before
    target_file.unlink()
    assert _snapshot(copy) == before
    assert _snapshot(export) == before
