"""The rubric document: the shape ``docs/caller-contract.md`` section 2 spells for ``clo/rubric.json``.

This module holds shape only. Validating a rubric file against its spelling, and computing the
declared summaries, live elsewhere.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from clo.models.plugin import Question, SubjectScope


class _Shape(BaseModel):
    """Base for every rubric type: immutable, and no key the contract does not declare."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Predicate(_Shape):
    comparator: Literal["lt", "le", "gt", "ge", "eq", "ne"]
    threshold: bool | int | float


class SummaryDeclaration(_Shape):
    summary_id: str
    question_id: str
    subject_scope: SubjectScope
    grouping: Literal["all"]
    operation: Literal["count", "fraction", "median", "range"]
    predicate: Predicate | None = None


class Rubric(_Shape):
    questions: list[Question] = []
    summaries: list[SummaryDeclaration] = []
