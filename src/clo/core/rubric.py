"""Reading and validating ``clo/rubric.json`` at a revision (caller contract section 2).

The rubric is part of the revision a command reads. A file that does not validate against its
spelling and the plugin's description refuses the command before any execution, listing every
field error with its path, code and correction.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import NoReturn

from pydantic import JsonValue, ValidationError

from clo.core.git_ops import read_blob
from clo.core.operation_error import OperationError
from clo.models.plugin import DomainDescription
from clo.models.rubric import Rubric

RUBRIC_PATH = "clo/rubric.json"
_UNION_TAGS = frozenset({"bool", "int", "float", "str"})
_NUMERIC = frozenset({"integer", "float"})


def read_rubric(project: Path, revision: str) -> Rubric:
    """The rubric ``revision`` holds, checked for shape only, or an empty one when it holds none.

    Raises ``INVALID_REQUEST`` at stage ``input`` with every shape problem in ``details.errors``.
    """
    blob = read_blob(revision, RUBRIC_PATH, cwd=project)
    if blob is None:
        return Rubric()
    try:
        data = json.loads(blob)
    except ValueError:
        _raise([_error("rubric", "FIELD_VALUE", "Write clo/rubric.json as a JSON document.")])
    try:
        return Rubric.model_validate(data)
    except ValidationError as exc:
        _raise(_shape_errors(exc))


def load_rubric(project: Path, revision: str, description: DomainDescription) -> Rubric:
    """The rubric ``revision`` holds, or an empty one when it holds none.

    Raises ``INVALID_REQUEST`` at stage ``input`` with every problem in ``details.errors``.
    """
    rubric = read_rubric(project, revision)
    if errors := _meaning_errors(rubric, description):
        _raise(errors)
    return rubric


def _raise(errors: list[dict[str, JsonValue]]) -> NoReturn:
    raise OperationError(
        "INVALID_REQUEST",
        "input",
        "The rubric is not valid for this plugin.",
        "Correct the listed fields of clo/rubric.json and run again.",
        {"errors": list(errors)},
    )


def _error(path: str, code: str, correction: str) -> dict[str, JsonValue]:
    return {"path": path, "code": code, "correction": correction}


def _shape_errors(exc: ValidationError) -> list[dict[str, JsonValue]]:
    errors: list[dict[str, JsonValue]] = []
    for item in exc.errors():
        location = list(item["loc"])
        while location and location[-1] in _UNION_TAGS:
            location.pop()
        path = _path(location)
        kind = item["type"]
        if kind == "missing":
            errors.append(_error(path, "FIELD_REQUIRED", f"Add the required key {location[-1]}."))
        elif kind == "extra_forbidden":
            errors.append(_error(path, "FIELD_UNKNOWN", f"Remove {location[-1]}; it is not a key."))
        elif kind in ("literal_error", "enum"):
            errors.append(_error(path, "FIELD_VALUE", "Use a value from the closed set."))
        else:
            errors.append(_error(path, "FIELD_TYPE", "Give the value the type the contract spells."))
    return errors


def _path(location: list[int | str]) -> str:
    path = "rubric"
    for part in location:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path


def _meaning_errors(rubric: Rubric, description: DomainDescription) -> list[dict[str, JsonValue]]:
    errors: list[dict[str, JsonValue]] = []
    declared = {m.measurement_id for m in description.measurements}
    seen: set[str] = set()
    for index, question in enumerate(rubric.questions):
        where = f"rubric.questions[{index}]"
        if question.question_id in seen:
            errors.append(
                _error(f"{where}.question_id", "FIELD_VALUE", "Give each question a unique ID.")
            )
        seen.add(question.question_id)
        if question.source == "run":
            if question.measurement is None:
                errors.append(
                    _error(
                        f"{where}.measurement",
                        "FIELD_REQUIRED",
                        "Name the measurement the plugin declares for a run question.",
                    )
                )
            elif question.measurement not in declared:
                errors.append(
                    _error(
                        f"{where}.measurement",
                        "ID_UNKNOWN",
                        "Name a measurement the plugin declares: "
                        + (", ".join(sorted(declared)) or "it declares none")
                        + ".",
                    )
                )
        elif question.subject_scope != "output":
            errors.append(
                _error(
                    f"{where}.subject_scope", "FIELD_VALUE", "Ask a vlm question of an output."
                )
            )
    errors.extend(_summary_errors(rubric))
    return errors


def _summary_errors(rubric: Rubric) -> list[dict[str, JsonValue]]:
    errors: list[dict[str, JsonValue]] = []
    types = {q.question_id: q.answer_type for q in rubric.questions}
    seen: set[str] = set()
    for index, summary in enumerate(rubric.summaries):
        where = f"rubric.summaries[{index}]"
        if summary.summary_id in seen:
            errors.append(
                _error(f"{where}.summary_id", "FIELD_VALUE", "Give each summary a unique ID.")
            )
        seen.add(summary.summary_id)
        if summary.question_id not in types:
            errors.append(
                _error(
                    f"{where}.question_id", "ID_UNKNOWN", "Name a question the rubric declares."
                )
            )
        elif summary.operation in ("median", "range") and types[summary.question_id] not in _NUMERIC:
            errors.append(
                _error(
                    f"{where}.operation",
                    "FIELD_VALUE",
                    "Use median or range only over an integer or float question.",
                )
            )
        if summary.operation == "fraction" and summary.predicate is None:
            errors.append(
                _error(f"{where}.predicate", "FIELD_REQUIRED", "Give fraction a predicate.")
            )
    return errors

