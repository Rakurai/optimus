"""A batch keeps what the run reported about its failures, so a restart loses neither (issue 324, R7).

``batch.json`` stores ``counts.completed`` (the samples that produced output) and the run's
``failures``, and ``clo show --view batches`` reports both on each batch entry in the spelling of
the run result.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact, Subject
from tests.plugin_support import (
    SamplingPlugin,
    batch_files,
    clo,
    document,
    make_project,
    ref,
    run,
)

LOST = {
    "responsibility": "candidate",
    "kind": "execution_error",
    "message": "Sample 2 stopped before it produced an output.",
    "subject": {"execution_id": "exec-x", "sample_id": "sample-2"},
}


class LosesSecondSample(SamplingPlugin):
    """Realizes every requested sample but keeps no output for ``sample-2`` and says why."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        full = super().execute(request)
        fact = FailureFact(
            responsibility="candidate",
            kind="execution_error",
            message=str(LOST["message"]),
            subject=Subject(execution_id="exec-x", sample_id="sample-2"),
        )
        return full.model_copy(
            update={
                "outputs": [o for o in full.outputs if o.sample_id != "sample-2"],
                "failures": [fact],
            }
        )


def _listed(project: Path) -> list[dict[str, Any]]:
    shown = document(clo(project, "show", "HEAD", "--view", "batches"))
    batches: list[dict[str, Any]] = shown["batches"]
    return batches


def test_a_batch_lists_the_samples_that_completed_and_the_failures_of_its_run(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(LosesSecondSample))
    result = document(run(project, {"count": 3}))

    (entry,) = _listed(project)

    assert result["counts"]["completed"] == 2
    assert entry["batch_id"] == result["batch_id"]
    assert entry["counts"] == {"samples_requested": 3, "samples_actual": 3, "completed": 2}
    assert entry["failures"] == result["failures"] == [LOST]


def test_the_stored_record_holds_both_so_a_listing_needs_no_run_to_have_happened_now(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(LosesSecondSample))
    document(run(project, {"count": 3}))

    (path,) = batch_files(project)
    stored = json.loads(path.read_text())

    assert stored["counts"]["completed"] == 2
    assert stored["failures"] == [LOST]


def test_a_batch_of_a_clean_run_lists_every_sample_completed_and_no_failures(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(SamplingPlugin))
    document(run(project, {"count": 2}))

    (entry,) = _listed(project)

    assert entry["counts"] == {"samples_requested": 2, "samples_actual": 2, "completed": 2}
    assert entry["failures"] == []
