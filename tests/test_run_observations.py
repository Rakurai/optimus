"""What ``clo run`` reports as answers and summaries for the rubric's questions (R2, R3, R6).

Each case drives the real command against ``ObservingPlugin`` of ``tests/plugin_support.py`` and
reads the result document. Optimus reports one observation per requested question and subject. An
answer the plugin never returned, or returned in a form the question cannot take, is unavailable
with a reason, and ``false``, ``0`` and the empty string stay available answers. The expected
summaries come from the PRD's M2 example.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from clo.models.plugin import ObservationRequest, Observation
from tests.plugin_support import (
    Answer,
    ObservingPlugin,
    Unanswered,
    clo,
    document,
    make_project,
    ref,
    rubric_text,
    run,
    run_question,
    summary_declaration,
)

QUESTIONS = [
    run_question("q-duration", "execution", "float", measurement="run_duration"),
    run_question("q-ticks", "sample", "integer", measurement="tick_count"),
    run_question("q-flag", "output", "boolean", measurement="flag"),
    run_question("q-note", "output", "text", measurement="note"),
]


def _project(
    tmp_path: Path,
    answers: dict[str, Sequence[Answer]],
    questions: list[dict[str, Any]],
    summaries: list[dict[str, Any]] | None = None,
) -> Path:
    """A project whose plugin returns ``answers`` for the rubric made from ``questions``."""
    name = f"Answering{abs(hash(str(answers) + str(questions))):x}"
    plugin = type(name, (ObservingPlugin,), {"answers": answers, "__module__": __name__})
    plugin.__qualname__ = name
    globals()[name] = plugin
    rubric = rubric_text(questions, summaries or [])
    return make_project(tmp_path, f"{__name__}:{name}", files={"clo/rubric.json": rubric})


def _by_key(result: dict[str, Any]) -> dict[tuple[str, str | None, str | None], dict[str, Any]]:
    """The observations keyed by question, sample and output, so no test relies on their order."""
    return {
        (o["question_id"], o["subject"].get("sample_id"), o["subject"].get("output_id")): o
        for o in result["observations"]
    }


def test_each_question_gets_one_observation_per_subject_in_the_scope_with_values_kept(
    tmp_path: Path,
) -> None:
    project = _project(
        tmp_path,
        {
            "q-duration": [12.5],
            "q-ticks": [0, 3],
            "q-flag": [False, True],
            "q-note": ["", "ok"],
        },
        QUESTIONS,
    )

    result = document(clo(project, "run", "--count", "2"))

    found = _by_key(result)
    assert len(result["observations"]) == 7
    assert result["summaries"] == []
    execution_id = result["execution_id"]
    duration = found[("q-duration", None, None)]
    assert duration["subject"] == {"execution_id": execution_id}
    assert (duration["availability"], duration["value"], duration["source"]) == (
        "available",
        12.5,
        "run",
    )
    assert duration["provenance"]["plugin"] == "fake-plugin"
    assert duration["provenance"]["revision"] == "r1"
    assert duration["provenance"]["measurement"] == "run_duration"
    ticks = {sample: found[("q-ticks", sample, None)] for sample in ("sample-1", "sample-2")}
    assert [t["value"] for t in ticks.values()] == [0, 3]
    assert type(ticks["sample-1"]["value"]) is int
    assert ticks["sample-2"]["subject"] == {"execution_id": execution_id, "sample_id": "sample-2"}
    flag = found[("q-flag", "sample-1", "output-1-1")]
    assert flag["value"] is False
    assert flag["subject"] == {
        "execution_id": execution_id,
        "sample_id": "sample-1",
        "output_id": "output-1-1",
    }
    assert flag["output"] == result["outputs"][0]
    assert found[("q-note", "sample-1", "output-1-1")]["value"] == ""
    assert found[("q-note", "sample-2", "output-2-1")]["value"] == "ok"
    assert all(o["availability"] == "available" for o in result["observations"])


def test_an_answer_the_plugin_gives_up_or_never_returns_is_unavailable_and_distinct_from_zero(
    tmp_path: Path,
) -> None:
    project = _project(
        tmp_path,
        {"q-ticks": [0], "q-note": [Unanswered("blurred"), ""]},
        [QUESTIONS[1], QUESTIONS[3]],
    )

    result = document(clo(project, "run", "--count", "2"))

    found = _by_key(result)
    assert len(result["observations"]) == 4
    zero = found[("q-ticks", "sample-1", None)]
    assert (zero["availability"], zero["value"]) == ("available", 0)
    never_returned = found[("q-ticks", "sample-2", None)]
    assert never_returned["availability"] == "unavailable"
    assert "value" not in never_returned
    assert never_returned["reason"]
    assert never_returned["provenance"]["plugin"] == "fake-plugin"
    gave_up = found[("q-note", "sample-1", "output-1-1")]
    assert (gave_up["availability"], gave_up["reason"]) == ("unavailable", "blurred")
    assert "value" not in gave_up
    empty = found[("q-note", "sample-2", "output-2-1")]
    assert (empty["availability"], empty["value"]) == ("available", "")


@pytest.mark.parametrize(
    ("question", "value"),
    [
        (run_question("q-1", "execution", "integer"), "seven"),
        (run_question("q-1", "execution", "integer"), True),
        (run_question("q-1", "execution", "float"), float("nan")),
        (run_question("q-1", "execution", "integer", bounds={"min": 0}), -1),
        (run_question("q-1", "execution", "text", allowed_values=["a", "b"]), "c"),
    ],
    ids=["wrong-type", "boolean-for-integer", "not-finite", "out-of-bounds", "not-allowed"],
)
def test_an_answer_the_question_cannot_take_is_recorded_as_unavailable_without_its_value(
    tmp_path: Path, question: dict[str, Any], value: Answer
) -> None:
    project = _project(tmp_path, {"q-1": [value]}, [question])

    result = document(run(project))

    (observation,) = result["observations"]
    assert observation["availability"] == "unavailable"
    assert "value" not in observation
    assert observation["reason"]


class ObserveRaises(ObservingPlugin):
    def observe(self, request: ObservationRequest) -> Sequence[Observation]:
        self.calls.append("observe")
        raise RuntimeError("do not leak")


def test_an_observe_failure_keeps_the_output_and_leaves_every_answer_unavailable_with_a_warning(
    tmp_path: Path,
) -> None:
    rubric = rubric_text(
        [QUESTIONS[1], QUESTIONS[2]], [summary_declaration("s-count", "q-ticks", "sample", "count")]
    )
    project = make_project(tmp_path, ref(ObserveRaises), files={"clo/rubric.json": rubric})

    done = run(project)

    result = document(done)
    assert len(result["outputs"]) == 1
    assert result["counts"]["completed"] == 1
    assert {o["question_id"] for o in result["observations"]} == {"q-ticks", "q-flag"}
    assert all(
        o["availability"] == "unavailable" and o["reason"] and "value" not in o
        for o in result["observations"]
    )
    (warning,) = result["warnings"]
    assert warning.startswith("infrastructure: ")
    assert "RuntimeError" in warning
    assert "do not leak" not in done.stdout + done.stderr
    assert result["summaries"] == [
        {"summary_id": "s-count", "value": 0, "total": 1, "available": 0, "missing": 1}
    ]


def test_an_observe_failure_under_an_empty_rubric_still_keeps_the_output_and_warns(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(ObserveRaises))

    result = document(run(project))

    assert len(result["outputs"]) == 1
    assert (result["observations"], result["summaries"]) == ([], [])
    (warning,) = result["warnings"]
    assert warning.startswith("infrastructure: ")
    assert "RuntimeError" in warning


def test_declared_summaries_report_value_and_coverage_in_declaration_order(
    tmp_path: Path,
) -> None:
    project = _project(
        tmp_path,
        {"q-ticks": [0, 4]},
        [QUESTIONS[1]],
        [
            summary_declaration("s-median", "q-ticks", "sample", "median"),
            summary_declaration(
                "s-fraction",
                "q-ticks",
                "sample",
                "fraction",
                predicate={"comparator": "gt", "threshold": 0},
            ),
            summary_declaration("s-count", "q-ticks", "sample", "count"),
            summary_declaration("s-range", "q-ticks", "sample", "range"),
        ],
    )

    result = document(clo(project, "run", "--count", "3"))

    coverage = {"total": 3, "available": 2, "missing": 1}
    assert result["summaries"] == [
        {"summary_id": "s-median", "value": 2, **coverage},
        {"summary_id": "s-fraction", "value": 0.5, **coverage},
        {"summary_id": "s-count", "value": 2, **coverage},
        {"summary_id": "s-range", "value": 4, **coverage},
    ]
