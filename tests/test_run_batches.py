"""``clo run`` keeps each run as a batch and continues the sample sequence at a revision (R1, R2).

A batch is a record under the run's directory in ``clo/output/``, outside Git. Later runs at the
same revision ask the plugin for the samples that follow the highest recorded sample index. Each
case drives the real command against the fake plugins of ``tests/plugin_support.py``.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact
from tests.plugin_support import (
    RecordingPlugin,
    SamplingPlugin,
    batch_files,
    document,
    error,
    make_project,
    manifest,
    project_history,
    ref,
    run,
    run_directory,
)


class Plugin(SamplingPlugin):
    pass


class SingleRealization(SamplingPlugin):
    realizable = 1
    limitation = "single_realization"


class Ignoring(RecordingPlugin):
    """Always realizes sample 1, whatever index it was asked to start from."""


class InfrastructureDown(SamplingPlugin):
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


def _record(project: Path, result: dict[str, object]) -> dict[str, object]:
    path = run_directory(project, str(result["run_id"])) / "batch.json"
    assert path.is_file()
    return json.loads(path.read_text())  # type: ignore[no-any-return]


def test_a_run_records_a_batch_under_its_run_directory(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    result = document(run(project, {"count": 2}))

    record = _record(project, result)
    assert record["batch_id"] == result["batch_id"]
    assert record["execution_id"] == result["execution_id"]
    assert record["at"] == result["at"]
    assert datetime.fromisoformat(str(record["time"])).utcoffset() is not None
    assert record["counts"] == {"samples_requested": 2, "samples_actual": 2, "completed": 2}
    assert record["failures"] == []
    assert record["outputs"] == result["outputs"]
    assert record["observations"] == result["observations"]
    assert record["summaries"] == result["summaries"]
    assert "sampling_limitation" not in record


def test_a_reported_sampling_limitation_is_kept_with_the_batch(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(SingleRealization))

    result = document(run(project, {"count": 3}))

    record = _record(project, result)
    assert record["counts"] == {"samples_requested": 3, "samples_actual": 1, "completed": 1}
    assert record["sampling_limitation"] == "single_realization"


def test_a_later_run_never_changes_an_earlier_batch(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    first = document(run(project))
    first_file = run_directory(project, first["run_id"]) / "batch.json"
    before = first_file.read_bytes()

    second = document(run(project, {"count": 2}))

    assert first_file.read_bytes() == before
    assert len(batch_files(project)) == 2
    assert _record(project, second)["batch_id"] != first["batch_id"]


def test_a_run_that_ends_in_an_error_records_no_batch(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(InfrastructureDown))

    failure = error(run(project), 2)

    assert failure["code"] == "INFRASTRUCTURE_UNAVAILABLE"
    assert batch_files(project) == []


def test_the_next_run_at_a_revision_continues_the_sample_sequence(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    document(run(project, {"count": 2}))
    second = document(run(project, {"count": 3}))

    executed, observed = Plugin.seen["execute"], Plugin.seen["observe"]
    assert (executed.first_sample_index, executed.count) == (3, 3)
    assert observed.request.first_sample_index == 3
    assert [o["sample_id"] for o in second["outputs"]] == ["sample-3", "sample-4", "sample-5"]
    assert second["counts"]["samples_actual"] == 3

    document(run(project))
    assert Plugin.seen["execute"].first_sample_index == 6


def test_the_sequence_continues_after_the_samples_a_batch_realized(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(SingleRealization))

    document(run(project, {"count": 3}))
    document(run(project, {"count": 3}))

    assert SingleRealization.seen["execute"].first_sample_index == 2


def test_each_revision_has_its_own_sample_sequence(tmp_path: Path) -> None:
    files = {"clo/manifest.json": manifest(ref(Plugin))}
    project, (first, second) = project_history(
        tmp_path, [{**files, "a.txt": "1"}, {**files, "a.txt": "2"}]
    )

    document(run(project, {"at": first, "count": 2}))
    assert Plugin.seen["execute"].first_sample_index == 1
    document(run(project, {"at": second}))
    assert Plugin.seen["execute"].first_sample_index == 1
    document(run(project, {"at": first}))
    assert Plugin.seen["execute"].first_sample_index == 3


def test_a_run_on_head_and_a_run_at_its_commit_share_one_sequence(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    head = document(run(project, {"count": 2}))
    document(run(project, {"at": head["at"]}))

    assert Plugin.seen["execute"].first_sample_index == 3


def test_a_plugin_that_ignores_the_sample_index_still_gets_the_next_one(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Ignoring))

    document(run(project))
    document(run(project))

    assert Ignoring.seen["execute"].first_sample_index == 2
