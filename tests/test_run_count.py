"""``clo run --count`` requests samples and reports requested and realized counts (R2, R3).

Each case drives the real command against ``SamplingPlugin`` of ``tests/plugin_support.py``, which
realizes the samples a test lets it. The realized count comes from the plugin's sample records,
and ``completed`` from the samples that produced output.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact
from tests.plugin_support import (
    SamplingPlugin,
    clo,
    document,
    error,
    make_project,
    ref,
    run,
)


class Plugin(SamplingPlugin):
    pass


class Limited(SamplingPlugin):
    realizable = 2


class SingleRealization(SamplingPlugin):
    realizable = 1
    limitation = "single_realization"


class TwoOutputs(SamplingPlugin):
    outputs_per_sample = 2


class LosesTheLastSample(SamplingPlugin):
    """Three samples were realized, but the third produced no output and a failure says why."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        result = super().execute(request)
        return result.model_copy(
            update={
                "outputs": result.outputs[:2],
                "failures": [
                    FailureFact(
                        responsibility="infrastructure",
                        kind="partial_output",
                        message="Sample 3 was not produced.",
                    )
                ],
            }
        )


def _counts(requested: int, actual: int, completed: int) -> dict[str, int]:
    return {
        "samples_requested": requested,
        "samples_actual": actual,
        "attempts": 1,
        "completed": completed,
        "abandoned": 0,
    }


@pytest.mark.parametrize("via", ["flag", "request"])
def test_count_requests_that_many_samples_from_index_one_and_reports_them(
    tmp_path: Path, via: str
) -> None:
    project = make_project(tmp_path, ref(Plugin))

    done = clo(project, "run", "--count", "3") if via == "flag" else run(project, {"count": 3})

    result = document(done)
    executed, observed = Plugin.seen["execute"], Plugin.seen["observe"]
    assert (executed.count, executed.first_sample_index) == (3, 1)
    assert (observed.request.count, observed.request.first_sample_index) == (3, 1)
    assert [s.sample_id for s in observed.result.samples] == ["sample-1", "sample-2", "sample-3"]
    assert result["counts"] == _counts(3, 3, 3)
    assert [o["sample_id"] for o in result["outputs"]] == ["sample-1", "sample-2", "sample-3"]
    assert "sampling_limitation" not in result
    attempt = executed.evidence_dir
    for number in (1, 2, 3):
        assert (attempt / f"outputs/sample-{number}/output-{number}-1.txt").read_bytes() == (
            f"sample {number} output 1".encode()
        )


def test_the_realized_count_comes_from_the_plugins_sample_records(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Limited))

    result = document(run(project, {"count": 3}))

    assert result["counts"] == _counts(3, 2, 2)
    assert len(result["outputs"]) == 2
    assert "sampling_limitation" not in result


def test_a_single_realization_limitation_is_reported_in_the_result(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(SingleRealization))

    result = document(run(project, {"count": 3}))

    assert result["counts"] == _counts(3, 1, 1)
    assert result["sampling_limitation"] == "single_realization"


@pytest.mark.parametrize(
    ("value", "code"), [("0", "FIELD_BOUNDS"), ("-2", "FIELD_BOUNDS"), ("two", "FIELD_TYPE")]
)
def test_a_flag_count_below_one_or_not_an_integer_is_refused_as_a_request_count_is(
    tmp_path: Path, value: str, code: str
) -> None:
    project = make_project(tmp_path, ref(Plugin))

    failure = error(clo(project, "run", "--count", value), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_REQUEST",
        "refusal",
        "input",
    )
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("count", code)
    assert "execute" not in Plugin.calls


def test_a_count_given_by_flag_and_in_the_request_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    failure = error(clo(project, "run", "--count", "2", request={"count": 2}), 1)

    assert failure["code"] == "INVALID_REQUEST"
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("count", "FIELD_VALUE")
    assert "execute" not in Plugin.calls


def test_completed_counts_samples_that_produced_output_when_a_failure_became_a_warning(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(LosesTheLastSample))

    result = document(run(project, {"count": 3}))

    assert result["counts"] == _counts(3, 3, 2)
    assert [o["sample_id"] for o in result["outputs"]] == ["sample-1", "sample-2"]
    assert result["warnings"] == ["infrastructure: Sample 3 was not produced."]


def test_completed_counts_samples_not_their_outputs(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(TwoOutputs))

    result = document(run(project, {"count": 2}))

    assert len(result["outputs"]) == 4
    assert result["counts"] == _counts(2, 2, 2)
