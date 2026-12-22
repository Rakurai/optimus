"""``clo run`` writes its progress to the event file (R5, C3).

The default file is ``clo/output/<run_id>/events.jsonl`` and ``--events`` names another. Each line
is one JSON object with ``kind``, ``run_id``, ``sequence``, ``time``, ``operation``, the identities
the final record carries and a ``payload``. Nothing reaches standard output or standard error.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from clo.core.active_operation import read_active
from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact, ObservationRequest
from tests.git_helpers import current_branch
from tests.plugin_support import (
    ObservingPlugin,
    clo,
    document,
    error,
    event_lines,
    make_project,
    ref,
    rubric_text,
    run,
    run_directory,
    run_question,
)

TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")
RUBRIC = rubric_text([run_question("q-ticks", "execution")])


class Quiet(ObservingPlugin):
    pass


class Watching(ObservingPlugin):
    """Records, from inside ``observe``, what the event file and ``clo status`` show so far."""

    def observe(self, request: ObservationRequest) -> list[Any]:
        project = request.request.evidence_dir.parents[4]
        active = read_active(project)
        assert active is not None
        path = Path(active.events_file)
        lines = event_lines(path if path.is_absolute() else project / path)
        self.seen["active"] = active
        self.seen["kinds"] = [line["kind"] for line in lines]
        return list(super().observe(request))


class InfrastructureDown(ObservingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        return ExecutionResult(
            failures=[
                FailureFact(
                    responsibility="infrastructure",
                    kind="service_unavailable",
                    message="The renderer is down.",
                )
            ]
        )


class CandidateBroken(ObservingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        return ExecutionResult(
            failures=[
                FailureFact(
                    responsibility="candidate", kind="execution_error", message="It did not run."
                )
            ]
        )


def _project(tmp_path: Path, plugin: type) -> Path:
    return make_project(tmp_path, ref(plugin), files={"clo/rubric.json": RUBRIC})


def _only_event_file(project: Path) -> Path:
    (path,) = (project / "clo" / "output").glob("*/events.jsonl")
    return path


def test_a_run_writes_the_progress_of_each_stage_with_the_identities_of_its_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path, Quiet)
    monkeypatch.setattr(Quiet, "answers", {"q-ticks": [4]})

    result = document(run(project, {"count": 2}))

    run_id = result["run_id"]
    events = event_lines(run_directory(project, run_id) / "events.jsonl")
    assert [e["kind"] for e in events] == [
        "operation_started",
        "execution_started",
        "sample_available",
        "output_available",
        "sample_available",
        "output_available",
        "observation_available",
        "operation_finished",
    ]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert {e["run_id"] for e in events} == {run_id}
    assert {e["operation"] for e in events} == {"run"}
    assert all(TIME.match(e["time"]) for e in events)
    started, execution, first_sample, first_output, second_sample, second_output, observed, done = (
        events
    )
    assert started["payload"] == {
        "branch": current_branch(cwd=project),
        "at": result["at"],
        "pinned_revision": result["pinned_revision"],
        "events_file": f"clo/output/{run_id}/events.jsonl",
    }
    attempt = Quiet.seen["execute"].attempt_id
    assert (execution["execution_id"], execution["attempt_id"]) == (
        result["execution_id"],
        attempt,
    )
    assert execution["payload"] == {"samples_requested": 2}
    for sample, number in ((first_sample, 1), (second_sample, 2)):
        assert sample["sample_id"] == f"sample-{number}"
        assert sample["execution_id"] == result["execution_id"]
        assert sample["payload"] == {"samples_requested": 2, "samples_actual": number}
    for output_event, output in zip((first_output, second_output), result["outputs"], strict=True):
        assert output_event["payload"] == {"output": output, "provisional": True}
        assert output_event["output_id"] == output["output_id"]
        assert output_event["sample_id"] == output["sample_id"]
        assert output_event["execution_id"] == result["execution_id"]
    assert observed["payload"] == {"observation": result["observations"][0]}
    assert observed["execution_id"] == result["execution_id"]
    assert done["payload"] == {"disposition": "succeeded"}
    assert "commit" not in done["payload"]


def test_the_event_file_shows_progress_while_the_run_is_still_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path, Watching)
    monkeypatch.setattr(Watching, "answers", {"q-ticks": [4]})

    result = document(run(project))

    assert Watching.seen["kinds"] == [
        "operation_started",
        "execution_started",
        "sample_available",
        "output_available",
    ]
    assert Watching.seen["active"].events_file == f"clo/output/{result['run_id']}/events.jsonl"


@pytest.mark.parametrize("where", ["inside", "outside"])
def test_events_names_the_file_and_status_reports_it_as_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    project = _project(tmp_path, Watching)
    monkeypatch.setattr(Watching, "answers", {"q-ticks": [4]})
    if where == "inside":
        target = project / "clo" / "output" / "named" / "run.jsonl"
        reported = "clo/output/named/run.jsonl"
    else:
        target = tmp_path / "streams" / "run.jsonl"
        reported = str(target)

    result = document(clo(project, "run", "--events", str(target)))

    assert Watching.seen["active"].events_file == reported
    assert [e["kind"] for e in event_lines(target)][-1] == "operation_finished"
    assert {e["run_id"] for e in event_lines(target)} == {result["run_id"]}
    assert not (run_directory(project, result["run_id"]) / "events.jsonl").exists()


def test_a_named_event_file_is_appended_to_and_never_rewritten(tmp_path: Path) -> None:
    project = _project(tmp_path, Quiet)
    target = tmp_path / "streams" / "run.jsonl"
    first = document(clo(project, "run", "--events", str(target)))
    earlier = target.read_text()

    second = document(clo(project, "run", "--events", str(target)))

    assert target.read_text().startswith(earlier)
    lines = event_lines(target)
    first_lines = [e for e in lines if e["run_id"] == first["run_id"]]
    second_lines = [e for e in lines if e["run_id"] == second["run_id"]]
    assert len(first_lines) + len(second_lines) == len(lines)
    assert [e["sequence"] for e in second_lines] == list(range(1, len(second_lines) + 1))


def test_an_infrastructure_halt_ends_the_stream_with_the_halt(tmp_path: Path) -> None:
    project = _project(tmp_path, InfrastructureDown)

    failure = error(run(project), 2)

    events = event_lines(_only_event_file(project))
    last = events[-1]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert last["kind"] == "operation_halted"
    assert last["payload"] == {
        "code": failure["code"],
        "stage": failure["stage"],
        "message": failure["message"],
        "guidance": failure["guidance"],
        "continuation": "none",
        "failures": failure["details"]["failures"],
    }
    assert [e["kind"] for e in events].count("operation_halted") == 1


def test_a_candidate_failure_ends_the_stream_as_abandoned(tmp_path: Path) -> None:
    project = _project(tmp_path, CandidateBroken)

    failure = error(run(project), 1)

    assert failure["code"] == "EXECUTION_FAILED"
    last = event_lines(_only_event_file(project))[-1]
    assert (last["kind"], last["payload"]) == (
        "operation_finished",
        {
            "disposition": "abandoned",
            "code": "EXECUTION_FAILED",
            "message": failure["message"],
            "failures": failure["details"]["failures"],
        },
    )


def test_a_refusal_before_the_run_begins_writes_no_event_and_no_file(tmp_path: Path) -> None:
    project = _project(tmp_path, Quiet)
    target = tmp_path / "streams" / "run.jsonl"

    failure = error(clo(project, "run", "--events", str(target), request={"count": 0}), 1)

    assert failure["code"] == "INVALID_REQUEST"
    assert not target.exists()
    assert list((project / "clo").glob("output/**/events.jsonl")) == []
