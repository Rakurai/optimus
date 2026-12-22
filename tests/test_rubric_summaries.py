"""The rubric document and the declared summaries computed from stored answers (R1, R3, M2).

The rubric type holds the shape the caller contract spells for ``clo/rubric.json``. The summary
function is pure: it reads the declarations and the observations and nothing else, so each case
builds valid observations with ``make_observation`` and states the expected summary from the PRD's
M2 rules, not from the implementation.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from clo.models.plugin import Question, Subject
from tests.plugin_support import Answer, Unanswered, make_observation

CALLER_FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures" / "caller"
GONE = Unanswered("no answer")


def _declaration(operation: str, **extra: object) -> object:
    from clo.models.rubric import SummaryDeclaration

    return SummaryDeclaration.model_validate(
        {
            "summary_id": "s-1",
            "question_id": "q-1",
            "subject_scope": "sample",
            "grouping": "all",
            "operation": operation,
            **extra,
        }
    )


def _summarize(declaration: object, answers: list[Answer]) -> dict[str, object]:
    """The one summary for ``declaration`` over one sample-scope answer per entry of ``answers``."""
    from clo.core.summaries import summarize

    observations = [
        make_observation(
            "q-1", answer, subject=Subject(execution_id="exec-1", sample_id=f"sample-{n}")
        )
        for n, answer in enumerate(answers, start=1)
    ]
    (summary,) = summarize([declaration], observations)  # type: ignore[list-item]
    return summary.model_dump(mode="json", exclude_none=True)


def test_the_rubric_fixture_loads_and_round_trips() -> None:
    from clo.models.rubric import Rubric

    document = json.loads((CALLER_FIXTURES / "rubric.json").read_text())

    rubric = TypeAdapter(Rubric).validate_python(document)

    assert [q.question_id for q in rubric.questions][:2] == ["q-duration", "q-warning-count"]
    assert [s.summary_id for s in rubric.summaries] == ["s-duration-median", "s-lighthouse-fraction"]
    assert all(isinstance(q, Question) for q in rubric.questions)
    assert TypeAdapter(Rubric).dump_python(rubric, mode="json", exclude_none=True) == document


def test_the_m2_example_gives_median_two_and_fraction_one_half_over_two_of_three() -> None:
    answers: list[Answer] = [0, 4, GONE]
    coverage = {"total": 3, "available": 2, "missing": 1}

    median = _summarize(_declaration("median"), answers)
    fraction = _summarize(
        _declaration("fraction", predicate={"comparator": "gt", "threshold": 0}), answers
    )

    assert median == {"summary_id": "s-1", "value": 2, **coverage}
    assert fraction == {"summary_id": "s-1", "value": 0.5, **coverage}


def test_count_and_range_use_the_available_answers_only() -> None:
    answers: list[Answer] = [0, 4, GONE]

    assert _summarize(_declaration("count"), answers)["value"] == 2
    assert _summarize(_declaration("range"), answers)["value"] == 4


def test_an_even_number_of_values_has_the_mean_of_the_two_middle_values_as_its_median() -> None:
    assert _summarize(_declaration("median"), [10, 1, 3, 2])["value"] == 2.5


@pytest.mark.parametrize(
    ("comparator", "expected"),
    [("lt", 1 / 3), ("le", 2 / 3), ("gt", 1 / 3), ("ge", 2 / 3), ("eq", 1 / 3), ("ne", 2 / 3)],
)
def test_a_fraction_applies_the_comparator_to_the_available_answers(
    comparator: str, expected: float
) -> None:
    declaration = _declaration("fraction", predicate={"comparator": comparator, "threshold": 2})

    summary = _summarize(declaration, [1, 2, 3])

    assert summary["value"] == pytest.approx(expected)
    assert summary["available"] == 3


def test_a_fraction_over_booleans_leaves_the_unavailable_answers_out_of_its_denominator() -> None:
    declaration = _declaration("fraction", predicate={"comparator": "eq", "threshold": True})

    summary = _summarize(declaration, [True, False, False, GONE])

    assert summary["value"] == pytest.approx(1 / 3)
    assert (summary["total"], summary["available"], summary["missing"]) == (4, 3, 1)


def test_false_zero_and_the_empty_string_are_available_answers() -> None:
    assert _summarize(_declaration("count"), [False, 0, ""])["available"] == 3
    assert _summarize(_declaration("count"), ["", "a", GONE])["value"] == 2


@pytest.mark.parametrize("operation", ["median", "range", "fraction"])
def test_with_no_available_answer_only_a_count_has_a_value_and_it_is_zero(operation: str) -> None:
    extra = {"predicate": {"comparator": "gt", "threshold": 0}} if operation == "fraction" else {}

    summary = _summarize(_declaration(operation, **extra), [GONE, GONE])

    assert summary == {"summary_id": "s-1", "total": 2, "available": 0, "missing": 2}
    counted = _summarize(_declaration("count"), [GONE, GONE])
    assert counted == {"summary_id": "s-1", "value": 0, "total": 2, "available": 0, "missing": 2}
    assert type(counted["value"]) is int


def test_only_the_declared_summaries_are_computed_and_in_declaration_order() -> None:
    from clo.core.summaries import summarize
    from clo.models.rubric import SummaryDeclaration

    declarations = [
        SummaryDeclaration.model_validate(
            {
                "summary_id": summary_id,
                "question_id": question_id,
                "subject_scope": "sample",
                "grouping": "all",
                "operation": "count",
            }
        )
        for summary_id, question_id in [("s-b", "q-2"), ("s-a", "q-1")]
    ]
    observations = [make_observation(q, 1, subject=Subject(execution_id="e", sample_id="s"))
                    for q in ("q-1", "q-2", "q-3")]

    summaries = summarize(declarations, observations)

    assert [s.summary_id for s in summaries] == ["s-b", "s-a"]
    assert summarize([], observations) == []


def test_the_run_result_fixture_with_answers_round_trips_and_its_summaries_recompute() -> None:
    from clo.core.summaries import summarize
    from clo.models import caller
    from clo.models.rubric import Rubric

    result = json.loads((CALLER_FIXTURES / "result-run-rubric.json").read_text())
    rubric = Rubric.model_validate_json((CALLER_FIXTURES / "rubric.json").read_text())

    value = TypeAdapter(caller.RunResult).validate_python(result)

    assert TypeAdapter(caller.RunResult).dump_python(
        value, mode="json", exclude_none=True
    ) == result
    recomputed = summarize(rubric.summaries, value.observations)
    assert [s.model_dump(mode="json", exclude_none=True) for s in recomputed] == result["summaries"]
