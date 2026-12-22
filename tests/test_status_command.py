"""``clo status`` reads the project's active writer without probing its lock (O11)."""

from __future__ import annotations

from pathlib import Path

from clo.core.active_operation import hold_project
from tests.plugin_support import RecordingPlugin, clo, document, make_project, ref


def test_status_on_an_idle_project_reports_nothing_active(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))

    assert document(clo(project, "status")) == {
        "operation": "status",
        "disposition": "succeeded",
        "active": False,
        "unfinished": [],
    }


def test_status_reports_the_operation_that_holds_the_project(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))

    with hold_project(
        project, kind="run", run_id="run-9", branch="main", events_file="clo/output/run-9/events.jsonl"
    ):
        reported = document(clo(project, "status"))

    assert reported == {
        "operation": "status",
        "disposition": "succeeded",
        "active": True,
        "kind": "run",
        "run_id": "run-9",
        "branch": "main",
        "events_file": "clo/output/run-9/events.jsonl",
        "unfinished": [],
    }
