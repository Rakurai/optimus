"""Declared summaries computed from stored answers (PRD M2).

Pure: the functions read declarations and observations and nothing else. Only the summaries a
rubric declares are computed, and none ranks, aggregates across questions or judges a goal.
"""

from __future__ import annotations

import operator
import statistics
from collections.abc import Callable, Sequence

from clo.models.caller import Summary
from clo.models.plugin import AnswerValue, Observation
from clo.models.rubric import Predicate, SummaryDeclaration

_COMPARATORS: dict[str, Callable[[AnswerValue, AnswerValue], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
    "eq": operator.eq,
    "ne": operator.ne,
}


def summarize(
    declarations: Sequence[SummaryDeclaration], observations: Sequence[Observation]
) -> list[Summary]:
    """One summary per declaration, in declaration order, over its question's observations."""
    return [_summarize_one(declaration, observations) for declaration in declarations]


def _summarize_one(
    declaration: SummaryDeclaration, observations: Sequence[Observation]
) -> Summary:
    matching = [o for o in observations if o.question_id == declaration.question_id]
    answers = [
        o.value for o in matching if o.availability == "available" and o.value is not None
    ]
    return Summary(
        summary_id=declaration.summary_id,
        value=_value(declaration, answers),
        total=len(matching),
        available=len(answers),
        missing=len(matching) - len(answers),
    )


def _value(declaration: SummaryDeclaration, answers: list[AnswerValue]) -> AnswerValue | None:
    if declaration.operation == "count":
        return len(answers)
    if declaration.operation == "fraction":
        if not answers or declaration.predicate is None:
            return None
        return sum(_satisfies(declaration.predicate, a) for a in answers) / len(answers)
    numbers = [a for a in answers if isinstance(a, int | float) and not isinstance(a, bool)]
    if not numbers:
        return None
    if declaration.operation == "median":
        return statistics.median(numbers)
    return max(numbers) - min(numbers)


def _satisfies(predicate: Predicate, answer: AnswerValue) -> bool:
    try:
        return _COMPARATORS[predicate.comparator](answer, predicate.threshold)
    except TypeError:
        return False
