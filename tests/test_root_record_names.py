"""The root record's `initial_artifact` and `watch` are validated on read by the same plain-name
rule that protects card artifact names: a tampered record is `FAILED` naming the file and never
leads a reader outside the folder (slice 402, R4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core import iteration_store
from clo.core.project_store import ProjectRecordError
from tests.iteration_support import error_of, start_project, status
from tests.plugin_support import install_plugin

TAMPERED = ["../x", "../../x", "/etc/hosts", "a/b", "a\\b", "..", ".", ""]


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch)
    work = tmp_path / "work"
    work.mkdir()
    return start_project(work)


def _tamper(folder: Path, field: str, value: str) -> None:
    path = folder / "project.json"
    record = json.loads(path.read_text())
    record[field] = value
    path.write_text(json.dumps(record))


@pytest.mark.parametrize("name", ["poster", "a.txt", "program", ".hidden", "with space"])
def test_a_plain_name_is_one_path_component(name: str) -> None:
    from clo.models.project import is_plain_name

    assert is_plain_name(name)


@pytest.mark.parametrize("name", [*TAMPERED, "a\0b"])
def test_a_name_that_is_not_one_path_component_is_not_plain(name: str) -> None:
    from clo.models.project import is_plain_name

    assert not is_plain_name(name)


@pytest.mark.parametrize("field", ["initial_artifact", "watch"])
@pytest.mark.parametrize("value", TAMPERED)
def test_status_reports_a_tampered_root_record_name_as_failed_naming_the_file(
    folder: Path, field: str, value: str
) -> None:
    _tamper(folder, field, value)

    error = error_of(status(folder))

    assert error["code"] == "FAILED"
    assert str(folder / "project.json") in str(error["message"])


@pytest.mark.parametrize("value", TAMPERED)
def test_exporting_the_initial_artifact_refuses_a_tampered_name_and_writes_nothing(
    folder: Path, value: str
) -> None:
    _tamper(folder, "initial_artifact", value)
    before = sorted(p for p in folder.parent.rglob("*"))

    with pytest.raises(ProjectRecordError, match=r"project\.json"):
        iteration_store.export_artifact(folder, "initial")

    assert sorted(p for p in folder.parent.rglob("*")) == before
