"""``clo run`` refuses an unreadable or malformed request file before any work (R1, R6).

A missing file, invalid JSON, or JSON that is not an object is the caller contract's
``INVALID_REQUEST`` with a field error. The refusal leaves the plugin unloaded and the project
unlocked. An absent ``--request`` and an empty file stay an empty request.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.plugin_support import RecordingPlugin, clo, document, error, make_project, ref


class Plugin(RecordingPlugin):
    pass


def _refused(project: Path, *args: str, stdin: str | None = None) -> dict[str, object]:
    failure = error(clo(project, "run", *args, stdin=stdin), 1)
    assert Plugin.calls == []
    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_REQUEST",
        "refusal",
        "input",
    )
    return failure


def test_a_missing_request_file_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    failure = _refused(project, "--request", str(tmp_path / "absent.json"))

    (field_error,) = failure["details"]["errors"]  # type: ignore[index]
    assert (field_error["path"], field_error["code"]) == ("request", "FIELD_VALUE")
    assert field_error["correction"]


@pytest.mark.parametrize("text", ["{not json", "[1, 2]", "3", '"text"', "null"])
def test_a_request_that_is_not_a_json_object_is_refused(tmp_path: Path, text: str) -> None:
    project = make_project(tmp_path, ref(Plugin))
    path = tmp_path / "request.json"
    path.write_text(text)

    failure = _refused(project, "--request", str(path))

    (field_error,) = failure["details"]["errors"]  # type: ignore[index]
    expected = "FIELD_VALUE" if text == "{not json" else "FIELD_TYPE"
    assert (field_error["path"], field_error["code"]) == ("request", expected)


def test_a_malformed_request_on_standard_input_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    failure = _refused(project, "--request", "-", stdin="{not json")

    (field_error,) = failure["details"]["errors"]  # type: ignore[index]
    assert field_error["code"] == "FIELD_VALUE"


def test_a_refused_request_leaves_no_project_lock(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    path = tmp_path / "request.json"
    path.write_text("[]")

    _refused(project, "--request", str(path))

    document(clo(project, "run"))


def test_an_empty_request_file_is_an_empty_request(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    path = tmp_path / "request.json"
    path.write_text("  \n")

    done = clo(project, "run", "--request", str(path))

    assert document(done)["counts"]
    assert json.loads(done.stdout)["observations"] == []
