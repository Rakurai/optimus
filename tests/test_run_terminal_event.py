"""The terminal event line says why a run ended without a result (issue 324, R9).

An abandoned run's ``operation_finished`` carries ``code`` and ``message`` of its error document,
and ``failures`` when the error carries them. A halted run's ``operation_halted`` carries
``failures`` the same way. A caller that reads only the event file learns what stderr said. A
succeeded run's terminal line stays ``{"disposition": "succeeded"}``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact
from tests.plugin_support import (
    RecordingPlugin,
    document,
    error,
    event_lines,
    make_project,
    ref,
    run,
    run_directory,
)


class Candidate(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        return ExecutionResult(
            failures=[
                FailureFact(
                    responsibility="candidate",
                    kind="execution_error",
                    message="The workflow stopped at node 14.",
                    diagnostic="Node 14 expected a 1024x1024 latent.",
                )
            ]
        )


class Unavailable(RecordingPlugin):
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


class Raises(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        raise RuntimeError("do not leak")


def _last(project: Path, run_id: str) -> dict[str, Any]:
    return event_lines(run_directory(project, run_id) / "events.jsonl")[-1]


def test_an_abandoned_run_ends_its_stream_with_the_code_message_and_failures(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Candidate))

    failure = error(run(project), 1)

    last = _last(project, failure["run_id"])
    assert last["kind"] == "operation_finished"
    assert last["payload"] == {
        "disposition": "abandoned",
        "code": "EXECUTION_FAILED",
        "message": failure["message"],
        "failures": failure["details"]["failures"],
    }


def test_a_halted_run_ends_its_stream_with_the_failures_its_error_carries(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Unavailable))

    failure = error(run(project), 2)

    last = _last(project, failure["run_id"])
    assert last["kind"] == "operation_halted"
    assert last["payload"]["code"] == "INFRASTRUCTURE_UNAVAILABLE"
    assert last["payload"]["message"] == failure["message"]
    assert last["payload"]["failures"] == failure["details"]["failures"]


def test_a_halt_whose_error_carries_no_failures_adds_none(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Raises))

    failure = error(run(project), 2)

    last = _last(project, failure["run_id"])
    assert last["kind"] == "operation_halted"
    assert "failures" not in last["payload"]
    assert "failures" not in (failure.get("details") or {})


def test_a_succeeded_run_ends_its_stream_with_the_disposition_alone(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))

    result = document(run(project))

    assert _last(project, result["run_id"])["payload"] == {"disposition": "succeeded"}
