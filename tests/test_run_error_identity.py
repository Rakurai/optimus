"""An error document of ``clo run`` carries the run's identity (R2, C2, caller contract section 3).

Once the run id exists, which is after the project and the revision resolve, every error document
holds ``run_id`` and the ``pinned_revision``, so a caller can find the event file and evidence of
an abandoned or halted run. A refusal before that point holds neither.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact
from tests.plugin_support import (
    RecordingPlugin,
    clo,
    error,
    event_lines,
    make_project,
    project_history,
    ref,
    run,
)

CANDIDATE = FailureFact(
    responsibility="candidate",
    kind="execution_error",
    message="The workflow stopped.",
)


class CandidateBroken(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        return ExecutionResult(failures=[CANDIDATE])


class ExecuteRaises(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        raise RuntimeError("do not leak")


class Probing(RecordingPlugin):
    """During its own execution it asks for a second run."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        self.seen["nested"] = run(self.seen["project"])
        return super().execute(request)


def _head(project: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=project, check=True, capture_output=True, text=True
    ).stdout.strip()


def _only_event_file(project: Path) -> Path:
    (path,) = (project / "clo" / "output").glob("*/events.jsonl")
    return path


@pytest.mark.parametrize(
    ("plugin", "exit_code", "code"),
    [
        (CandidateBroken, 1, "EXECUTION_FAILED"),
        (ExecuteRaises, 2, "INFRASTRUCTURE_UNAVAILABLE"),
    ],
    ids=["abandoned", "halted"],
)
def test_an_abandoned_or_halted_run_names_its_run_and_revision_as_its_event_file_does(
    tmp_path: Path, plugin: type[RecordingPlugin], exit_code: int, code: str
) -> None:
    project = make_project(tmp_path, ref(plugin))

    failure = error(run(project), exit_code)

    assert failure["code"] == code
    assert failure["pinned_revision"] == _head(project)
    events = event_lines(_only_event_file(project))
    assert {line["run_id"] for line in events} == {failure["run_id"]}
    assert events[0]["payload"]["pinned_revision"] == failure["pinned_revision"]


@pytest.mark.parametrize("cause", ["request", "dirty-checkout"])
def test_a_refusal_after_the_run_id_exists_carries_the_run_id_and_revision(
    tmp_path: Path, cause: str
) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))
    request: dict[str, Any] | None = None
    if cause == "request":
        request = {"count": 0}
    else:
        (project / "untracked.txt").write_text("changes")

    failure = error(run(project, request), 1)

    assert failure["category"] == "refusal"
    assert failure["run_id"].startswith("run-")
    assert failure["pinned_revision"] == _head(project)


def test_a_refusal_of_a_run_at_a_revision_pins_that_revision_not_head(tmp_path: Path) -> None:
    files = {"clo/manifest.json": '{"id": "p", "name": "p", "plugin": "%s"}' % ref(RecordingPlugin)}
    project, (first, second) = project_history(
        tmp_path, [{**files, "a.txt": "1"}, {**files, "a.txt": "2"}]
    )

    failure = error(run(project, {"at": first, "count": 0}), 1)

    assert failure["pinned_revision"] == first != second


def test_a_run_refused_by_the_project_lock_carries_its_own_identity_not_the_holders(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Probing))
    Probing.seen["project"] = project
    run(project)

    refusal = error(Probing.seen["nested"], 1)

    assert refusal["code"] == "RUN_IN_PROGRESS"
    assert refusal["pinned_revision"] == _head(project)
    assert refusal["run_id"].startswith("run-")
    assert refusal["run_id"] != refusal["details"]["run_id"]


def test_a_refusal_before_the_run_id_exists_carries_neither_identity(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))

    unknown_revision = error(run(project, {"at": "no-such-revision"}), 1)
    (tmp_path / "bare").mkdir()
    no_manifest, _ = project_history(tmp_path / "bare", [{"a.txt": "1"}])
    not_a_project = error(clo(no_manifest, "run"), 1)

    assert unknown_revision["code"] == "REVISION_NOT_FOUND"
    assert not_a_project["code"] == "NOT_A_PROJECT"
    for refusal in (unknown_revision, not_a_project):
        assert "run_id" not in refusal
        assert "pinned_revision" not in refusal
