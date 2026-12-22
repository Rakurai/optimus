"""``clo run`` as a project writer (R5, G3, O11).

Another writer makes it refuse with ``RUN_IN_PROGRESS``, and ``clo status`` reports kind ``run``
while it runs and nothing once it ends. A missing project or a checkout with changes is refused
with its own code before any plugin hook is called.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from clo.models.plugin import ExecutionRequest, ExecutionResult
from tests.plugin_support import (
    RecordingPlugin,
    clo,
    document,
    error,
    make_project,
    ref,
    run,
)


class Probing(RecordingPlugin):
    """During its own execution it asks for a second run and for the project's status."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        self.seen["nested"] = run(self.seen["project"])
        self.seen["status"] = clo(self.seen["project"], "status")
        return super().execute(request)


def _git(project: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=project, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_a_second_run_is_refused_while_one_runs_and_status_reports_the_first(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Probing))
    Probing.seen["project"] = project

    outer = document(run(project))

    refusal = error(Probing.seen["nested"], 1)
    run_id = outer["run_id"]
    events_file = f"clo/output/{run_id}/events.jsonl"
    assert (refusal["code"], refusal["category"], refusal["stage"]) == (
        "RUN_IN_PROGRESS",
        "refusal",
        "project_state",
    )
    assert refusal["details"] == {"run_id": run_id, "kind": "run", "events_file": events_file}
    assert document(Probing.seen["status"]) == {
        "operation": "status",
        "disposition": "succeeded",
        "active": True,
        "kind": "run",
        "run_id": run_id,
        "branch": _git(project, "branch", "--show-current"),
        "at": outer["at"],
        "pinned_revision": outer["pinned_revision"],
        "events_file": events_file,
        "unfinished": [],
    }


def test_status_reports_nothing_active_once_the_run_has_ended(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))
    document(run(project))

    assert document(clo(project, "status")) == {
        "operation": "status",
        "disposition": "succeeded",
        "active": False,
        "unfinished": [],
    }


@pytest.mark.parametrize("layout", ["not-a-repository", "no-manifest"])
def test_a_missing_project_is_refused_without_touching_the_directory(
    tmp_path: Path, layout: str
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    if layout == "no-manifest":
        (project / "README.md").write_text("x\n")
        _git(project, "init")
        _git(project, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--allow-empty", "-m", "i")
    before = sorted(p.name for p in project.iterdir())

    failure = error(run(project), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "NOT_A_PROJECT",
        "refusal",
        "project_state",
    )
    assert sorted(p.name for p in project.iterdir()) == before


def test_a_checkout_with_changes_is_refused_and_names_the_changed_paths(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin), files={"src/a.py": "a = 1\n"})
    (project / "src" / "a.py").write_text("a = 2\n")
    (project / "notes.txt").write_text("new\n")

    failure = error(run(project), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "DIRTY_CHECKOUT",
        "refusal",
        "project_state",
    )
    assert sorted(failure["details"]["paths"]) == ["notes.txt", "src/a.py"]
    assert RecordingPlugin.calls == []
