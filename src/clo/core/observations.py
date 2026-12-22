"""One complete observation per requested question and subject (PRD M1, N3).

The plugin's observations are kept where they answer a requested pair and the question can take
their value. Every other pair is stored unavailable with a reason, so a gap is never silent and
``False``, ``0`` and the empty string stay answers.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from clo.models.plugin import (
    AnswerValue,
    ExecutionResult,
    Identity,
    Observation,
    OutputRecord,
    Provenance,
    Question,
    Settings,
    Subject,
)

NOT_RETURNED = "The plugin returned no observation for this question and subject."


def complete_observations(
    questions: Sequence[Question],
    *,
    execution_id: str,
    result: ExecutionResult,
    returned: Sequence[Observation],
    identity: Identity,
    settings: Settings,
    missing_reason: str = NOT_RETURNED,
) -> list[Observation]:
    """For each question in order and each of its subjects, the one observation to store.

    ``returned`` may hold observations for pairs nobody requested; those are dropped.
    """
    kept: dict[tuple[str, Subject], Observation] = {}
    for observation in returned:
        kept.setdefault((observation.question_id, observation.subject), observation)
    stored: list[Observation] = []
    for question in questions:
        for subject, output in _subjects(question, execution_id, result):
            plugin_made = kept.get((question.question_id, subject))
            stored.append(
                _stored(question, subject, output, plugin_made, identity, settings, missing_reason)
            )
    return stored


def _subjects(
    question: Question, execution_id: str, result: ExecutionResult
) -> list[tuple[Subject, OutputRecord | None]]:
    if question.subject_scope == "execution":
        return [(Subject(execution_id=execution_id), None)]
    if question.subject_scope == "sample":
        return [
            (Subject(execution_id=execution_id, sample_id=sample.sample_id), None)
            for sample in result.samples
        ]
    return [
        (
            Subject(
                execution_id=execution_id, sample_id=output.sample_id, output_id=output.output_id
            ),
            output,
        )
        for output in result.outputs
    ]


def _stored(
    question: Question,
    subject: Subject,
    output: OutputRecord | None,
    plugin_made: Observation | None,
    identity: Identity,
    settings: Settings,
    missing_reason: str,
) -> Observation:
    if plugin_made is None:
        return _unavailable(question, subject, output, identity, settings, missing_reason)
    if plugin_made.availability == "available":
        problem = _problem(question, plugin_made.value)
        if problem is not None:
            return _unavailable(question, subject, output, identity, settings, problem)
    if output is not None and plugin_made.output is None:
        return plugin_made.model_copy(update={"output": output})
    return plugin_made


def _unavailable(
    question: Question,
    subject: Subject,
    output: OutputRecord | None,
    identity: Identity,
    settings: Settings,
    reason: str,
) -> Observation:
    return Observation(
        subject=subject,
        question_id=question.question_id,
        source=question.source,
        availability="unavailable",
        reason=reason,
        output=output,
        provenance=Provenance(
            plugin=identity.plugin,
            revision=identity.revision,
            measurement=question.measurement if question.source == "run" else None,
            settings=settings,
            evidence=[],
        ),
    )


def _problem(question: Question, value: AnswerValue | None) -> str | None:
    """Why ``question`` cannot take ``value``, or ``None`` when it can."""
    kind = question.answer_type
    if value is None:
        return "The plugin returned an available observation without a value."
    is_bool = isinstance(value, bool)
    if kind == "boolean":
        ok = is_bool
    elif kind == "integer":
        ok = isinstance(value, int) and not is_bool
    elif kind == "float":
        ok = isinstance(value, int | float) and not is_bool
    else:
        ok = isinstance(value, str)
    if not ok:
        return f"The returned value is not of the question's answer type {kind}."
    if isinstance(value, float) and not math.isfinite(value):
        return "The returned value is not a finite number."
    if question.bounds is not None and isinstance(value, int | float) and not is_bool:
        low, high = question.bounds.min, question.bounds.max
        if (low is not None and value < low) or (high is not None and value > high):
            return "The returned value lies outside the question's bounds."
    allowed = question.allowed_values
    if allowed is not None and not any(
        value == a and isinstance(a, bool) == is_bool for a in allowed
    ):
        return "The returned value is not one the question allows."
    return None
