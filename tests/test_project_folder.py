"""Creation and recognition of a project through the CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app
from tests.iteration_support import history
from tests.plugin_support import PLUGIN_ID, install_plugin

cli = CliRunner(mix_stderr=False)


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
    tmp_path: Path,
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
    (branch,) = project["branches"]
    assert branch["name"] == "main"
    assert branch["from"] is None and branch["current"] is None
    page = json.loads(history(folder).stdout)
    assert page["items"] == [] and page["page"] == 1 and page["next_page"] is None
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
    tmp_path: Path,
) -> None:
    folder = tmp_path / "poster"

    refused = _start(tmp_path, folder, plugin="not-installed")

    error = _error(refused)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["plugin"]
    assert not folder.exists() or list(folder.iterdir()) == []


def test_status_outside_a_project_is_not_a_project(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    error = _error(_status(empty))

    assert error["code"] == "NOT_A_PROJECT"
