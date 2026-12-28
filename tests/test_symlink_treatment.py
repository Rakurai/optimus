"""One rule for symlinks in `start`: whatever path names a symlink (the supplied
`initial_artifact`, an `import_paths` entry or an entry nested in a copied directory) is copied as
a regular file or directory with the content of its target, wherever the target lives, and never
links back to the original. A supplied symlink is recorded under the name it was given, not its
target's. A cycle or a dangling link is refused as `initial_artifact` (slice 408, R4)."""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from tests.test_initial_artifact import (
    _assert_refused_naming_initial_artifact,
    _install,
    _make_program,
    _start,
    _started,
    _tree,
)

Scenario = tuple[Path, Path, Sequence[str] | None, str]
Refusal = tuple[Path, Sequence[str] | None, str]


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


def test_a_supplied_symlink_to_a_file_is_recorded_under_the_given_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "given.txt", None)
    target = _external_file(tmp_path)
    given = tmp_path / "original" / "given.txt"
    given.parent.mkdir()
    given.symlink_to(target)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, given)

    export = Path(str(project["initial_artifact"]))
    copy = folder / "artifacts" / "initial" / "given.txt"
    assert export.name == "given.txt" and export.parent.name == "initial"
    assert not (folder / "artifacts" / "initial" / "target.txt").exists()
    for placed in (export, copy):
        _assert_regular_everywhere(placed)
        assert placed.read_text() == "external content\n"


def test_a_supplied_symlink_to_a_directory_is_recorded_under_the_given_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "given", None)
    target = _external_directory(tmp_path)
    given = tmp_path / "original" / "given"
    given.parent.mkdir()
    given.symlink_to(target, target_is_directory=True)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, given)

    export = Path(str(project["initial_artifact"]))
    copy = folder / "artifacts" / "initial" / "given"
    assert export.name == "given"
    assert not (folder / "artifacts" / "initial" / "target-dir").exists()
    for placed in (export, copy):
        _assert_regular_everywhere(placed)
        assert _tree(placed) == _tree(target)


def test_import_paths_apply_inside_a_supplied_symlink_to_a_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "given", ("src",))
    target = _make_program(tmp_path / "elsewhere" / "target-dir")
    given = tmp_path / "original" / "given"
    given.parent.mkdir()
    given.symlink_to(target, target_is_directory=True)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, given)

    export = Path(str(project["initial_artifact"]))
    assert export.name == "given"
    assert sorted(_tree(export)) == ["src", "src/data.bin", "src/pkg", "src/pkg/core.py"]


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


def _supplied_cycle(tmp_path: Path) -> Refusal:
    first, second = tmp_path / "original" / "first", tmp_path / "original" / "second"
    first.parent.mkdir()
    first.symlink_to(second)
    second.symlink_to(first)
    return first, None, "does not exist"


def _supplied_dangling(tmp_path: Path) -> Refusal:
    given = tmp_path / "original" / "given"
    given.parent.mkdir()
    given.symlink_to(tmp_path / "original" / "nothing-here")
    return given, None, "does not exist"


def _entry_cycle(tmp_path: Path) -> Refusal:
    program = _make_program(tmp_path / "original" / "program")
    (program / "first").symlink_to(program / "second")
    (program / "second").symlink_to(program / "first")
    return program, ("first",), "first"


def _entry_dangling(tmp_path: Path) -> Refusal:
    program = _make_program(tmp_path / "original" / "program")
    (program / "dangling").symlink_to(tmp_path / "nothing-here")
    return program, ("dangling",), "dangling"


def _nested_cycle(tmp_path: Path) -> Refusal:
    program = _make_program(tmp_path / "original" / "program")
    (program / "src" / "loop").symlink_to(program)
    return program, None, "loop"


def _nested_dangling(tmp_path: Path) -> Refusal:
    program = _make_program(tmp_path / "original" / "program")
    (program / "src" / "dangling").symlink_to(tmp_path / "nothing-here")
    return program, None, "dangling"


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(_supplied_cycle, id="supplied-cycle"),
        pytest.param(_supplied_dangling, id="supplied-dangling"),
        pytest.param(_entry_cycle, id="import-path-cycle"),
        pytest.param(_entry_dangling, id="import-path-dangling"),
        pytest.param(_nested_cycle, id="nested-cycle"),
        pytest.param(_nested_dangling, id="nested-dangling"),
    ],
)
def test_a_symlink_cycle_or_dangling_link_is_refused_as_the_initial_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Callable[[Path], Refusal],
) -> None:
    supplied, import_paths, cause = scenario(tmp_path)
    _install(tmp_path, monkeypatch, supplied.name, import_paths)
    folder = tmp_path / "poster"

    refused = _start(tmp_path, folder, supplied)

    _assert_refused_naming_initial_artifact(refused, folder, cause)
    assert not os.path.lexists(folder)
