"""``clo start`` with an ``initial_artifact`` makes the project's own copy of existing work and an
independent editable export, creates no iteration, and leaves a project that survives its original,
its plugin and a move (slice 390; R1 to R6).

The recorded copy lives at ``artifacts/initial/<name>`` and the export at ``exports/initial/<name>``,
where ``<name>`` is the base name of the supplied file or directory (docs/architecture.md)."""

from __future__ import annotations

import json
import os
import shutil
import stat
from collections.abc import Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app
from tests.plugin_support import PLUGIN_ID, install_plugin, uninstall_plugin

cli = CliRunner(mix_stderr=False)

BINARY = bytes(range(256)) + b"\x00\xff\x00"
EMPTY_MAIN = [{"name": "main", "from": None, "current": None, "actions": []}]


def _start(tmp_path: Path, folder: Path, initial_artifact: Path):  # noqa: ANN202
    request = tmp_path / "start-request.json"
    request.write_text(
        json.dumps(
            {
                "folder": str(folder),
                "name": "poster",
                "plugin": PLUGIN_ID,
                "initial_artifact": str(initial_artifact),
            }
        )
    )
    return cli.invoke(app, ["start", "--request", str(request), "--output", "json"])


def _status(project: Path):  # noqa: ANN202
    return cli.invoke(app, ["status", "--project", str(project), "--output", "json"])


def _started(tmp_path: Path, folder: Path, original: Path) -> dict[str, object]:
    done = _start(tmp_path, folder, original)
    assert done.exit_code == 0, done.stderr
    return json.loads(done.stdout)


def _tree(root: Path) -> dict[str, bytes | None]:
    """Relative path to content (None for a directory) of everything under ``root``."""
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in sorted(root.rglob("*"))
    }


def _record_copy(folder: Path, export: Path) -> Path:
    return folder / "artifacts" / "initial" / export.name


def _install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    artifact: str,
    import_paths: Sequence[str] | None,
) -> Path:
    site = tmp_path / "site"
    install_plugin(site, monkeypatch, artifact=artifact, import_paths=import_paths)
    return site


def _make_program(root: Path) -> Path:
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "core.py").write_text("print('core')\n")
    (root / "src" / "data.bin").write_bytes(BINARY)
    run = root / "run.py"
    run.write_text("#!/usr/bin/env python3\nprint('run')\n")
    run.chmod(0o755)
    (root / ".venv" / "lib").mkdir(parents=True)
    (root / ".venv" / "lib" / "site.py").write_text("environment\n")
    (root / "notes.md").write_text("not declared\n")
    return root


def _assert_inspectable_empty_basis(project: dict[str, object]) -> None:
    assert project["branches"] == EMPTY_MAIN
    assert project["running"] is None


def test_a_file_is_copied_unchanged_with_content_and_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "document.txt", ("document.txt",))
    original = tmp_path / "original" / "poster.bin"
    original.parent.mkdir()
    original.write_bytes(BINARY)
    original.chmod(0o755)
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, original)

    export = Path(str(project["initial_artifact"]))
    assert export.is_absolute() and folder.resolve() in export.resolve().parents
    assert export.read_bytes() == BINARY
    assert _record_copy(folder, export).read_bytes() == BINARY
    assert stat.S_IMODE(export.stat().st_mode) & stat.S_IXUSR
    assert stat.S_IMODE(_record_copy(folder, export).stat().st_mode) & stat.S_IXUSR
    _assert_inspectable_empty_basis(project)
    assert not os.path.lexists(folder / ".git")
    assert json.loads(_status(folder).stdout) == project


def test_a_directory_with_import_paths_copies_only_the_declared_files_and_subdirectories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", ("src", "run.py"))
    original = _make_program(tmp_path / "original" / "program")
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, original)

    export = Path(str(project["initial_artifact"]))
    expected = {
        "src": None,
        "src/pkg": None,
        "src/pkg/core.py": b"print('core')\n",
        "src/data.bin": BINARY,
        "run.py": b"#!/usr/bin/env python3\nprint('run')\n",
    }
    assert _tree(export) == expected
    assert _tree(_record_copy(folder, export)) == expected
    assert stat.S_IMODE((export / "run.py").stat().st_mode) & stat.S_IXUSR
    _assert_inspectable_empty_basis(project)


def test_a_directory_without_import_paths_is_copied_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", None)
    original = _make_program(tmp_path / "original" / "program")
    folder = tmp_path / "poster"

    project = _started(tmp_path, folder, original)

    export = Path(str(project["initial_artifact"]))
    assert _tree(export) == _tree(original)
    assert _tree(_record_copy(folder, export)) == _tree(original)
    _assert_inspectable_empty_basis(project)


def test_editing_moving_or_deleting_the_original_leaves_the_copy_and_export_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", None)
    original = _make_program(tmp_path / "original" / "program")
    snapshot = _tree(original)
    folder = tmp_path / "poster"
    project = _started(tmp_path, folder, original)
    export = Path(str(project["initial_artifact"]))
    copy = _record_copy(folder, export)

    (original / "run.py").write_bytes(b"edited in place\n")
    (original / "src" / "data.bin").write_bytes(b"edited in place\n")
    assert _tree(copy) == snapshot and _tree(export) == snapshot

    shutil.rmtree(original)
    assert _tree(copy) == snapshot and _tree(export) == snapshot
    assert json.loads(_status(folder).stdout) == project


def test_editing_or_deleting_the_export_leaves_the_recorded_copy_and_current_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", None)
    original = _make_program(tmp_path / "original" / "program")
    snapshot = _tree(original)
    folder = tmp_path / "poster"
    project = _started(tmp_path, folder, original)
    export = Path(str(project["initial_artifact"]))
    copy = _record_copy(folder, export)

    (export / "run.py").write_bytes(b"edited in place\n")
    (export / "src" / "pkg" / "core.py").unlink()
    assert _tree(copy) == snapshot

    shutil.rmtree(export)
    status = _status(folder)
    assert status.exit_code == 0, status.stderr
    assert json.loads(status.stdout)["branches"] == EMPTY_MAIN
    assert _tree(copy) == snapshot


def test_a_project_stays_inspectable_after_the_plugin_original_and_folder_are_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _install(tmp_path, monkeypatch, "program", ("src", "run.py"))
    original = _make_program(tmp_path / "original" / "program")
    old = tmp_path / "poster"
    started = _started(tmp_path, old, original)
    export_before = Path(str(started["initial_artifact"]))
    expected = _tree(export_before)
    new = tmp_path / "elsewhere" / "poster-moved"
    new.parent.mkdir()

    uninstall_plugin(site, monkeypatch)
    shutil.rmtree(original.parent)
    shutil.move(old, new)
    status = _status(new)

    assert status.exit_code == 0, status.stderr
    export = Path(str(json.loads(status.stdout)["initial_artifact"]))
    assert export.is_absolute() and new.resolve() in export.resolve().parents
    assert _tree(export) == expected
    assert _tree(_record_copy(new, export)) == expected


def _source_with_selection_problem(root: Path) -> Path:
    program = _make_program(root / "original" / "program")
    (root / "original" / "secret.txt").write_text("outside the directory\n")
    return program


@pytest.mark.parametrize(
    ("import_paths", "cause"),
    [
        pytest.param(("src", "missing.py"), "missing.py", id="entry-absent-from-directory"),
        pytest.param(("src", "../secret.txt"), "../secret.txt", id="entry-escapes-by-dotdot"),
    ],
)
def test_start_refuses_an_import_path_that_is_absent_or_escapes_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    import_paths: tuple[str, ...],
    cause: str,
) -> None:
    _install(tmp_path, monkeypatch, "program", import_paths)
    original = _source_with_selection_problem(tmp_path)
    folder = tmp_path / "poster"

    refused = _start(tmp_path, folder, original)

    _assert_refused_naming_initial_artifact(refused, folder, cause)


def test_start_refuses_a_path_that_does_not_exist_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "document.txt", ("document.txt",))
    folder = tmp_path / "poster"
    missing = tmp_path / "no-such-file.txt"

    refused = _start(tmp_path, folder, missing)

    _assert_refused_naming_initial_artifact(refused, folder, "no-such-file.txt")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a platform with named pipes")
def test_start_refuses_a_path_that_is_neither_a_file_nor_a_directory_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "document.txt", ("document.txt",))
    pipe = tmp_path / "a-pipe"
    os.mkfifo(pipe)
    folder = tmp_path / "poster"

    refused = _start(tmp_path, folder, pipe)

    _assert_refused_naming_initial_artifact(refused, folder, "a-pipe")


def test_start_refuses_a_project_folder_inside_the_directory_it_would_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(tmp_path, monkeypatch, "program", None)
    original = _make_program(tmp_path / "original" / "program")
    folder = original / "project"

    refused = _start(tmp_path, folder, original)

    _assert_refused_naming_initial_artifact(refused, folder, str(folder))


def _assert_refused_naming_initial_artifact(done, folder: Path, cause: str) -> None:  # noqa: ANN001
    assert done.exit_code == 1
    assert "Traceback" not in done.stderr
    error = json.loads(done.stderr)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["initial_artifact"]
    assert cause in error["message"]
    assert not folder.exists() or list(folder.iterdir()) == []
