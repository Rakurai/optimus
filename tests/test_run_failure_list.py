"""``clo run`` reports the failure facts of a run that survived them as data (issue 324, R1).

Output that survives an infrastructure failure still exits 0 with a warning string per fact. The
result also carries ``failures``: the plugin's failure facts in the order it reported them and the
spelling of ``EXECUTION_FAILED``'s ``details.failures``. A hook failure that is not a plugin
failure fact stays a warning only, so ``failures`` is how a caller tells the two apart.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact, ObservationRequest
from tests.plugin_support import (
    ObservingPlugin,
    RecordingPlugin,
    document,
    make_project,
    ref,
    rubric_text,
    run,
    run_question,
)

PLUGIN_FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "plugin"
CANDIDATE_FACT: dict[str, Any] = json.loads((PLUGIN_FIXTURES / "failure-candidate.json").read_text())
SPARSE_FACT: dict[str, Any] = {
    "responsibility": "infrastructure",
    "kind": "partial_output",
    "message": "Two of three samples were not produced.",
}


class Partial(RecordingPlugin):
    """Produces its output and reports a candidate fact, then an infrastructure fact."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        usable = super().execute(request)
        facts = [FailureFact.model_validate(f) for f in (CANDIDATE_FACT, SPARSE_FACT)]
        return usable.model_copy(update={"failures": facts})


class ObserveRaises(ObservingPlugin):
    def observe(self, request: ObservationRequest) -> list[Any]:
        raise RuntimeError("do not leak")


def test_output_that_survives_failures_carries_each_fact_in_reported_order(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Partial))

    result = document(run(project))

    assert len(result["outputs"]) == 1
    assert result["failures"] == [CANDIDATE_FACT, SPARSE_FACT]
    assert result["warnings"] == [
        "candidate: The workflow stopped at node 14: input shapes do not match.",
        "infrastructure: Two of three samples were not produced.",
    ]


def test_a_run_that_failed_nothing_carries_an_empty_failures_list(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(RecordingPlugin))

    result = document(run(project))

    assert result["failures"] == []
    assert result["warnings"] == []


def test_a_failed_observation_hook_is_a_warning_and_not_a_failure_fact(tmp_path: Path) -> None:
    rubric = rubric_text([run_question("q-ticks", "sample")], [])
    project = make_project(tmp_path, ref(ObserveRaises), files={"clo/rubric.json": rubric})

    result = document(run(project))

    assert len(result["outputs"]) == 1
    assert result["failures"] == []
    assert [w for w in result["warnings"] if w.startswith("infrastructure:")]
