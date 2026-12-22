"""A hook that returns a wrongly typed value is an infrastructure failure, not a crash (R3, F1, N1).

``execute`` ends the run with ``INFRASTRUCTURE_UNAVAILABLE``, an error document and a terminal
``operation_halted`` line. A bad ``describe`` is a plugin that cannot describe itself and is
``PLUGIN_UNAVAILABLE``, like one that raises. A bad ``observe`` or ``analyze`` keeps the output and
leaves the affected answers unavailable behind an ``infrastructure:`` warning, as one that raises
does. The doubles here return invalid values on purpose; that is the fault under test.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from clo.models.plugin import (
    AnalysisRequest,
    DomainDescription,
    ExecutionRequest,
    ObservationRequest,
)
from tests.plugin_support import (
    AnalyzingPlugin,
    ObservingPlugin,
    RecordingPlugin,
    batch_files,
    document,
    error,
    event_lines,
    make_project,
    ref,
    rubric_text,
    run,
    run_question,
    vlm_question,
)


class ExecuteReturnsText(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> Any:
        super().execute(request)
        return "not an execution result"


class ExecuteReturnsNothing(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> Any:
        super().execute(request)


class DescribeReturnsText(RecordingPlugin):
    def describe(self) -> DomainDescription:
        return "not a description"  # type: ignore[return-value]


class ObserveReturnsNothing(ObservingPlugin):
    def observe(self, request: ObservationRequest) -> Any:
        super().observe(request)


class ObserveReturnsText(ObservingPlugin):
    def observe(self, request: ObservationRequest) -> Any:
        return ["not an observation"]


class AnalyzeReturnsNothing(AnalyzingPlugin):
    def analyze(self, request: AnalysisRequest) -> Any:
        super().analyze(request)


class AnalyzeReturnsWithoutObservations(AnalyzingPlugin):
    def analyze(self, request: AnalysisRequest) -> Any:
        return object()


def _project(tmp_path: Path, plugin: type, *, rubric: bool = True) -> Path:
    questions = [run_question("q-ticks"), vlm_question("q-seen")] if rubric else []
    files = {"clo/rubric.json": rubric_text(questions)}
    return make_project(tmp_path, ref(plugin), files=files)


def _terminal(project: Path) -> dict[str, Any]:
    (path,) = (project / "clo" / "output").glob("*/events.jsonl")
    return event_lines(path)[-1]


@pytest.mark.parametrize("plugin", [ExecuteReturnsText, ExecuteReturnsNothing])
def test_an_execute_that_returns_no_result_halts_with_a_document_and_a_terminal_event(
    tmp_path: Path, plugin: type[RecordingPlugin]
) -> None:
    project = _project(tmp_path, plugin, rubric=False)

    done = run(project)

    failure = error(done, 2)
    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INFRASTRUCTURE_UNAVAILABLE",
        "halt",
        "execution",
    )
    assert "execute" in failure["message"]
    assert "not an execution result" not in done.stderr
    assert _terminal(project)["kind"] == "operation_halted"
    assert _terminal(project)["payload"]["code"] == "INFRASTRUCTURE_UNAVAILABLE"
    assert batch_files(project) == []


def test_a_describe_that_returns_no_description_is_a_plugin_that_is_unavailable(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, DescribeReturnsText, rubric=False)

    failure = error(run(project), 1)

    assert (failure["code"], failure["stage"]) == ("PLUGIN_UNAVAILABLE", "project_state")
    assert "describe" in failure["message"]


@pytest.mark.parametrize("plugin", [ObserveReturnsNothing, ObserveReturnsText])
def test_an_observe_that_returns_no_observations_keeps_the_output_and_leaves_answers_unavailable(
    tmp_path: Path, plugin: type[RecordingPlugin]
) -> None:
    project = _project(tmp_path, plugin)

    result = document(run(project))

    assert len(result["outputs"]) == 1
    (warning,) = [w for w in result["warnings"] if w.startswith("infrastructure:")]
    assert "observe" in warning
    run_answers = [o for o in result["observations"] if o["source"] == "run"]
    assert [o["availability"] for o in run_answers] == ["unavailable"]
    assert len(batch_files(project)) == 1
    assert _terminal(project)["kind"] == "operation_finished"


@pytest.mark.parametrize("plugin", [AnalyzeReturnsNothing, AnalyzeReturnsWithoutObservations])
def test_an_analyze_that_returns_no_observations_keeps_the_output_and_leaves_answers_unavailable(
    tmp_path: Path, plugin: type[RecordingPlugin]
) -> None:
    project = _project(tmp_path, plugin)

    result = document(run(project))

    assert len(result["outputs"]) == 1
    (warning,) = [w for w in result["warnings"] if w.startswith("infrastructure:")]
    assert "analyze" in warning
    analyzed = [o for o in result["observations"] if o["source"] == "vlm"]
    assert [o["availability"] for o in analyzed] == ["unavailable"]
    assert len(batch_files(project)) == 1
