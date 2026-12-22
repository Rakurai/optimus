"""``clo run`` validates its request against the plugin's description before any execution (R1).

The plugin loads from the project's manifest and ``describe`` is the first hook called. A refusal
is the caller contract's ``INVALID_REQUEST`` with field errors, or ``PLUGIN_UNAVAILABLE`` when
there is no plugin to describe, and each leaves the plugin's other hooks uncalled.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.models.plugin import DomainDescription, Identity
from tests.plugin_support import (
    RecordingPlugin,
    clo,
    document,
    error,
    make_project,
    ref,
    run,
)


class Controlled(RecordingPlugin):
    description = DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"),
        surface=["src"],
        row_kinds=[],
        execution_controls=[
            {"name": "steps", "type": "integer", "default": 30, "bounds": {"min": 1, "max": 100}}
        ],
    )


class NotAPlugin:
    def describe(self) -> DomainDescription:
        return RecordingPlugin.description


class DescribeRaises(RecordingPlugin):
    def describe(self) -> DomainDescription:
        self.calls.append("describe")
        raise RuntimeError("secret detail")


@pytest.mark.parametrize(
    ("request_document", "path", "code"),
    [
        ({"surprise": 1}, "surprise", "FIELD_UNKNOWN"),
        ({"count": 0}, "count", "FIELD_BOUNDS"),
        ({"count": "two"}, "count", "FIELD_TYPE"),
        ({"execution_controls": {"bogus": 1}}, "execution_controls.bogus", "ID_UNKNOWN"),
        ({"at": "HEAD~1"}, "at", "FIELD_VALUE"),
        ({"combine": ["batch-1"]}, "combine", "FIELD_VALUE"),
    ],
)
def test_an_invalid_request_is_refused_with_a_field_error_before_any_execution(
    tmp_path: Path, request_document: object, path: str, code: str
) -> None:
    project = make_project(tmp_path, ref(Controlled))

    failure = error(run(project, request_document), 1)

    assert Controlled.calls == ["describe"]
    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_REQUEST",
        "refusal",
        "input",
    )
    assert failure["disposition"] == "refused"
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == (path, code)
    assert field_error["correction"]


def test_declared_execution_controls_reach_the_plugin_as_settings(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Controlled))

    document(run(project, {"execution_controls": {"steps": 5}, "count": 1}))

    assert Controlled.seen["execute"].settings == {"steps": 5}


def test_a_request_can_be_read_from_standard_input(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Controlled))

    done = clo(
        project, "run", "--request", "-", stdin=json.dumps({"execution_controls": {"steps": 7}})
    )

    document(done)
    assert Controlled.seen["execute"].settings == {"steps": 7}


@pytest.mark.parametrize(
    "plugin",
    [None, "no_such_module_for_clo_tests:Plugin", f"{__name__}:NotAPlugin", f"{__name__}:Missing"],
    ids=["unnamed", "unimportable", "not-a-plugin", "no-such-class"],
)
def test_a_project_without_a_loadable_plugin_is_refused(
    tmp_path: Path, plugin: str | None
) -> None:
    project = make_project(tmp_path, plugin)

    failure = error(run(project), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "PLUGIN_UNAVAILABLE",
        "refusal",
        "project_state",
    )
    assert failure["disposition"] == "refused"
    assert RecordingPlugin.calls == []


def test_a_describe_hook_that_raises_is_refused_and_records_only_the_exception_type(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(DescribeRaises))

    done = run(project)

    failure = error(done, 1)
    assert failure["code"] == "PLUGIN_UNAVAILABLE"
    assert "RuntimeError" in failure["message"]
    assert "secret detail" not in done.stderr
    assert DescribeRaises.calls == ["describe"]
