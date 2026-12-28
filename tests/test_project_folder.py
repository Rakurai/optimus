"""A project is one folder with a root record and no Git repository: ``clo start`` creates it in an
empty destination through an installed plugin, and ``clo status`` reads it back without the plugin
(slice 382; R1 to R5)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app
from tests.plugin_support import PLUGIN_ID, install_plugin, uninstall_plugin

cli = CliRunner(mix_stderr=False)
USAGE_ERROR = 2


def _start(tmp_path: Path, folder: Path, plugin: str = PLUGIN_ID):  # noqa: ANN202
    request = tmp_path / "start-request.json"
    request.write_text(json.dumps({"folder": str(folder), "name": "poster", "plugin": plugin}))
    return cli.invoke(app, ["start", "--request", str(request), "--output", "json"])


def _status(project: Path):  # noqa: ANN202
    return cli.invoke(app, ["status", "--project", str(project), "--output", "json"])


def _error(result) -> dict[str, object]:  # noqa: ANN001
    assert result.exit_code == 1
    return json.loads(result.stderr)


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    site = tmp_path / "site"
    install_plugin(site, monkeypatch)
    return site


@pytest.mark.usefixtures("site")
def test_start_into_an_empty_folder_creates_an_inspectable_project_without_git(
    tmp_path: Path
) -> None:
    folder = tmp_path / "poster"

    started = _start(tmp_path, folder)

    assert started.exit_code == 0, started.stderr
    project = json.loads(started.stdout)
    assert project["project"] == "poster"
    assert project["plugin"] == PLUGIN_ID
    assert project["initial_artifact"] is None
    assert project["default_branch"] == "main"
    assert project["running"] is None
    assert project["branches"] == [{"name": "main", "from": None, "current": None, "actions": []}]
    watch = Path(project["watch"])
    assert watch.is_absolute() and watch.exists() and folder.resolve() in watch.resolve().parents
    assert not os.path.lexists(folder / ".git")
    assert json.loads(_status(folder).stdout) == project


@pytest.mark.usefixtures("site")
def test_start_refuses_a_destination_that_already_holds_files(tmp_path: Path) -> None:
    folder = tmp_path / "poster"
    folder.mkdir()
    (folder / "notes.txt").write_text("keep me\n")

    refused = _start(tmp_path, folder)

    error = _error(refused)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["folder"]
    assert sorted(p.name for p in folder.iterdir()) == ["notes.txt"]
    assert (folder / "notes.txt").read_text() == "keep me\n"


@pytest.mark.usefixtures("site")
def test_start_with_an_unknown_plugin_names_the_plugin_field_and_creates_nothing(
    tmp_path: Path
) -> None:
    folder = tmp_path / "poster"

    refused = _start(tmp_path, folder, plugin="not-installed")

    error = _error(refused)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["plugin"]
    assert not folder.exists() or list(folder.iterdir()) == []


def test_status_still_answers_after_the_plugin_is_uninstalled(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "poster"
    started = json.loads(_start(tmp_path, folder).stdout)

    uninstall_plugin(site, monkeypatch)
    status = _status(folder)

    assert status.exit_code == 0, status.stderr
    assert json.loads(status.stdout) == started


@pytest.mark.usefixtures("site")
def test_status_after_the_folder_moves_returns_paths_that_exist_at_the_new_location(
    tmp_path: Path
) -> None:
    old = tmp_path / "poster"
    _start(tmp_path, old)
    new = tmp_path / "elsewhere" / "poster-moved"
    new.parent.mkdir()
    shutil.move(old, new)

    status = _status(new)

    assert status.exit_code == 0, status.stderr
    watch = Path(json.loads(status.stdout)["watch"])
    assert watch.is_absolute() and watch.exists()
    assert new.resolve() in watch.resolve().parents


def test_status_outside_a_project_is_not_a_project(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    error = _error(_status(empty))

    assert error["code"] == "NOT_A_PROJECT"


@pytest.mark.parametrize("command", ["optimize", "evaluate", "integrate", "history", "show"])
def test_the_retired_commands_are_gone(command: str) -> None:
    result = cli.invoke(app, [command, "--help"])

    assert result.exit_code == USAGE_ERROR
    assert "No such command" in result.stderr
