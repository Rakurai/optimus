"""A run names its revision in ``operation_started`` and in ``clo status`` (issue 324, R8).

Both carry ``at`` and ``pinned_revision``, the full SHA the run executes. ``branch`` is present only
when ``--at`` is absent (the checkout's branch) or names a branch (that branch), and is omitted,
never guessed, for a commit, a tag or any other revision spelling.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import git
import pytest

from clo.core.active_operation import hold_project
from clo.models.plugin import ExecutionRequest, ExecutionResult
from tests.git_helpers import create_branch_ref
from tests.plugin_support import (
    RecordingPlugin,
    clo,
    document,
    event_lines,
    manifest,
    project_history,
    ref,
    run,
    run_directory,
)


class AsksStatus(RecordingPlugin):
    """Reads ``clo status`` of its own project while it executes."""

    project: ClassVar[Path | None] = None

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        if self.project is not None:
            self.seen["status"] = document(clo(self.project, "status"))
        return super().execute(request)


def _history(tmp_path: Path) -> tuple[Path, str, str]:
    files = {"clo/manifest.json": manifest(ref(AsksStatus))}
    project, (first, second) = project_history(tmp_path, [files, {**files, "notes.txt": "later"}])
    return project, first, second


def _started(project: Path, result: dict[str, Any]) -> dict[str, Any]:
    first = event_lines(run_directory(project, result["run_id"]) / "events.jsonl")[0]
    assert first["kind"] == "operation_started"
    payload: dict[str, Any] = first["payload"]
    return payload


def test_a_run_at_a_commit_names_it_and_no_branch(tmp_path: Path) -> None:
    project, first, _ = _history(tmp_path)

    started = _started(project, document(run(project, {"at": first})))

    assert started["at"] == started["pinned_revision"] == first
    assert "branch" not in started


def test_a_run_at_a_tag_names_the_commit_and_no_branch(tmp_path: Path) -> None:
    project, first, _ = _history(tmp_path)
    git.Repo(project).create_tag("v1", ref=first)

    started = _started(project, document(run(project, {"at": "v1"})))

    assert started["at"] == started["pinned_revision"] == first
    assert "branch" not in started


def test_a_run_at_a_branch_names_that_branch_and_its_commit(tmp_path: Path) -> None:
    project, first, _ = _history(tmp_path)
    create_branch_ref("keep", at=first, cwd=project)

    started = _started(project, document(run(project, {"at": "keep"})))

    assert started["branch"] == "keep"
    assert started["at"] == started["pinned_revision"] == first


def test_a_run_without_at_names_the_checkouts_branch_and_head(tmp_path: Path) -> None:
    project, _, head = _history(tmp_path)
    branch = git.Repo(project).active_branch.name

    started = _started(project, document(run(project)))

    assert started["branch"] == branch
    assert started["at"] == started["pinned_revision"] == head


def test_status_during_a_run_at_a_commit_names_the_revision_and_no_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, first, _ = _history(tmp_path)
    monkeypatch.setattr(AsksStatus, "project", project)

    document(run(project, {"at": first}))

    seen = AsksStatus.seen["status"]
    assert seen["active"] is True
    assert seen["kind"] == "run"
    assert seen["at"] == seen["pinned_revision"] == first
    assert "branch" not in seen


def test_status_during_a_run_without_at_names_branch_and_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _, head = _history(tmp_path)
    branch = git.Repo(project).active_branch.name
    monkeypatch.setattr(AsksStatus, "project", project)

    document(run(project))

    seen = AsksStatus.seen["status"]
    assert seen["branch"] == branch
    assert seen["at"] == seen["pinned_revision"] == head


def test_status_reports_the_revision_a_holder_recorded(tmp_path: Path) -> None:
    project, first, _ = _history(tmp_path)

    with hold_project(
        project,
        kind="run",
        run_id="run-9",
        branch=None,
        events_file="clo/output/run-9/events.jsonl",
        at=first,
        pinned_revision=first,
    ):
        reported = document(clo(project, "status"))

    assert reported == {
        "operation": "status",
        "disposition": "succeeded",
        "active": True,
        "kind": "run",
        "run_id": "run-9",
        "at": first,
        "pinned_revision": first,
        "events_file": "clo/output/run-9/events.jsonl",
        "unfinished": [],
    }
