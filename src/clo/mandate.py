"""Contract 4 mandate: describe, accept-time validation with defaults, and rubric extension."""

from __future__ import annotations

import asyncio
import copy
import math
import re
from pathlib import Path
from typing import Any

from loam.client import Client, Refused
from loam.models import Change
from loam.reader import Reader, ReaderError
from loam.validation import (
    LIMIT_KEYS,
    usable_basis,
    validate_inputs,
    validate_limits,
    validate_rubric,
)

from clo.evidence import inspection_type, retained_path

Errors = list[dict[str, str]]

DEFAULT_MAX_TRIES = 5
DEFAULT_SAMPLES = 1
LIMITS = {"max_tries": 50, "seconds": 86400}
COMPARATORS = ("lt", "le", "eq", "ne", "ge", "gt")
RELATIVE = ("difference", "fractional_reduction", "fractional_increase")
CONDITION_TYPES = ("mechanical", "interpretive")
SENSES = ("minimize", "maximize")
FIELDS = {
    "start",
    "donor",
    "references",
    "goal",
    "scope",
    "context",
    "first_idea",
    "max_tries",
    "seconds",
    "inputs",
    "execution_inputs",
    "controls",
    "samples",
    "work_limits",
    "rubric",
    "objective",
    "conditions",
}


def _err(errors: Errors, field: str, message: str) -> None:
    errors.append({"field": field, "message": message})


def _is_num(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _is_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def describe() -> dict[str, Any]:
    """Settings, effective defaults, limits and condition forms. Loam work limits default in Loam."""
    return {
        "defaults": {
            "max_tries": DEFAULT_MAX_TRIES,
            "samples": DEFAULT_SAMPLES,
            "seconds": None,
            "work_limits": {},
        },
        "limits": dict(LIMITS),
        "conditions": {
            "comparators": list(COMPARATORS),
            "relative": list(RELATIVE),
            "types": list(CONDITION_TYPES),
        },
    }


def _get(raw: dict[str, Any], key: str, default: object) -> object:
    value = raw.get(key)
    return default if value is None else value


def _positive_int(value: object, field: str, ceiling: int | None, errors: Errors) -> int:
    if type(value) is not int or value < 1:
        _err(errors, field, "must be a positive integer")
        return 1
    if ceiling is not None and value > ceiling:
        _err(errors, field, f"exceeds the limit of {ceiling}")
    return int(value)


def _text(value: object, field: str, errors: Errors) -> str:
    if not _is_str(value):
        _err(errors, field, "must be a nonempty string")
        return ""
    return str(value)


def _ids(
    raw: dict[str, Any], known: dict[str, Change], root: Path, errors: Errors
) -> tuple[Change | None, Change | None, list[str]]:
    """Resolve start, donor and references to usable ended changes with retained artifacts."""
    start = donor = None
    if "start" not in raw:
        _err(errors, "start", "required: name a change or null to construct from scratch")
    elif raw["start"] is not None:
        start = usable_basis(raw["start"], "start", known, root, errors)
    if raw.get("donor") is not None:
        donor = usable_basis(raw["donor"], "donor", known, root, errors)
        if "start" in raw and raw["start"] is None:
            _err(errors, "donor", "integration needs a starting change")
        elif donor is not None and start is not None and donor.id == start.id:
            _err(errors, "donor", "donor must differ from the starting change")
    refs_in = _get(raw, "references", [])
    refs: list[str] = []
    if not isinstance(refs_in, list):
        _err(errors, "references", "must be a list of change IDs")
        return start, donor, refs
    for i, r in enumerate(refs_in):
        at = f"references.{i}"
        if usable_basis(r, at, known, root, errors) is None:
            continue
        if r in refs or (donor is not None and r == donor.id):
            _err(errors, at, f"duplicate reference {r!r}")
        else:
            refs.append(r)
    return start, donor, refs


def _objective(value: object, summaries: set[str], errors: Errors) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        _err(errors, "objective", "must be an object {summary_id, sense}")
        return None
    extra = sorted(set(value) - {"summary_id", "sense"})
    if extra:
        _err(errors, "objective", f"unknown fields: {', '.join(map(str, extra))}")
    sid, sense = value.get("summary_id"), value.get("sense")
    if not isinstance(sid, str) or sid not in summaries:
        _err(errors, "objective.summary_id", f"unknown summary {sid!r}")
    if sense not in SENSES:
        _err(errors, "objective.sense", f"must be one of {', '.join(SENSES)}")
    return {"summary_id": sid, "sense": sense}


def _condition(
    c: object,
    at: str,
    summaries: set[str],
    start: Change | None,
    known: dict[str, Change],
    root: Path,
    errors: Errors,
) -> dict[str, Any]:
    if not isinstance(c, dict):
        _err(errors, at, "must be an object")
        return {}
    kind = c.get("type")
    if kind == "interpretive":
        extra = sorted(set(c) - {"type", "text", "reference"})
        if extra:
            _err(errors, at, f"unknown fields: {', '.join(map(str, extra))}")
        ref = c.get("reference")
        if ref is not None and usable_basis(ref, f"{at}.reference", known, root, errors) is None:
            ref = None
        return {"type": kind, "text": _text(c.get("text"), f"{at}.text", errors), "reference": ref}
    if kind != "mechanical":
        _err(errors, f"{at}.type", f"must be one of {', '.join(CONDITION_TYPES)}")
        return {}
    extra = sorted(set(c) - {"type", "summary_id", "comparator", "threshold", "relative"})
    if extra:
        _err(errors, at, f"unknown fields: {', '.join(map(str, extra))}")
    sid = c.get("summary_id")
    if not isinstance(sid, str) or sid not in summaries:
        _err(errors, f"{at}.summary_id", f"unknown summary {sid!r}")
    if c.get("comparator") not in COMPARATORS:
        _err(errors, f"{at}.comparator", f"must be one of {', '.join(COMPARATORS)}")
    if not _is_num(c.get("threshold")):
        _err(errors, f"{at}.threshold", "must be a finite number")
    rel = c.get("relative")
    if rel is not None:
        if rel not in RELATIVE:
            _err(errors, f"{at}.relative", f"must be one of {', '.join(RELATIVE)} or null")
        elif start is not None and start.outcome != "completed":
            _err(errors, f"{at}.relative", f"starting change {start.id!r} is not executable")
    return {
        "type": kind,
        "summary_id": sid,
        "comparator": c.get("comparator"),
        "threshold": c.get("threshold"),
        "relative": rel,
    }


def _check_references(
    reader: Reader, rubric: dict[str, Any], required: set[str], errors: Errors
) -> None:
    questions = {s["question"] for s in rubric["summaries"] if s["id"] in required}
    for i, question in enumerate(rubric["questions"]):
        if question["id"] not in questions or question["method"] != "judge":
            continue
        ref = question["parameters"].get("reference")
        path = ref.get("path") if isinstance(ref, dict) else ref
        if not isinstance(path, str):
            continue
        try:
            file = Path(path)
            if not file.is_absolute() or (
                isinstance(ref, dict) and ref.get("location") == "project"
            ):
                file = retained_path(reader, path)
            if file.is_file() and not inspection_type(file):
                _err(
                    errors,
                    f"rubric.questions.{i}.parameters.reference",
                    "Unsupported judgment reference. Choose an inspectable still or text file.",
                )
        except (OSError, ReaderError):
            # Missing material follows the ordinary unavailable evidence rules.
            continue


async def validate(root: Path, raw: object) -> dict[str, Any]:
    """Return the accepted, default-resolved mandate or raise ``Refused`` with all field errors."""
    errors: Errors = []
    if not isinstance(raw, dict):
        raise Refused([{"field": "mandate", "message": "must be an object"}])
    extra = sorted(set(raw) - FIELDS)
    if extra:
        _err(errors, "mandate", f"unknown fields: {', '.join(map(str, extra))}")

    try:
        reader = Reader(root)
        known = {c.id: c for c in reader.changes()}
    except ReaderError as exc:
        raise Refused([{"field": "project", "message": str(exc)}]) from exc

    start, donor, refs = _ids(raw, known, root, errors)
    goal = _text(raw.get("goal"), "goal", errors)
    scope = _text(raw.get("scope"), "scope", errors)
    context = _get(raw, "context", "")
    if not isinstance(context, str):
        _err(errors, "context", "must be a string")
        context = ""
    idea = raw.get("first_idea")
    if idea is not None and not _is_str(idea):
        _err(errors, "first_idea", "must be a nonempty string or null")
        idea = None
    max_tries = _positive_int(
        _get(raw, "max_tries", DEFAULT_MAX_TRIES), "max_tries", LIMITS["max_tries"], errors
    )
    seconds = raw.get("seconds")
    if seconds is not None and (not _is_num(seconds) or seconds <= 0):
        _err(errors, "seconds", "must be a positive number or null")
        seconds = None
    elif seconds is not None and seconds > LIMITS["seconds"]:
        _err(errors, "seconds", f"exceeds the limit of {LIMITS['seconds']}")
    samples = _positive_int(_get(raw, "samples", DEFAULT_SAMPLES), "samples", None, errors)
    inputs = validate_inputs(_get(raw, "inputs", {}), "inputs", root, errors)
    execution_inputs = validate_inputs(
        _get(raw, "execution_inputs", {}), "execution_inputs", root, errors
    )
    controls = _get(raw, "controls", {})
    if not isinstance(controls, dict):
        _err(errors, "controls", "must be an object")
        controls = {}

    work_errors: Errors = []
    work_limits = validate_limits(
        _get(raw, "work_limits", {}), set(LIMIT_KEYS), await Client().limits(), work_errors
    )
    errors.extend(
        {
            "field": "work_" + e["field"] if e["field"].startswith("limits") else e["field"],
            "message": e["message"],
        }
        for e in work_errors
    )

    description = await Client().describe(reader.project.adapter)
    rubric = validate_rubric(_get(raw, "rubric", {}), "rubric", errors, description.get("methods"))
    summaries = {s["id"] for s in rubric["summaries"]}
    objective = _objective(raw.get("objective"), summaries, errors)
    conditions_in = _get(raw, "conditions", [])
    conditions: list[dict[str, Any]] = []
    if not isinstance(conditions_in, list):
        _err(errors, "conditions", "must be a list")
    else:
        conditions = [
            _condition(c, f"conditions.{i}", summaries, start, known, root, errors)
            for i, c in enumerate(conditions_in)
        ]
    if raw.get("start") is None and "start" in raw:
        for i, c in enumerate(conditions):
            if c.get("relative") is not None:
                _err(
                    errors, f"conditions.{i}.relative", "a relative target needs a starting change"
                )

    if not errors:
        required = {c["summary_id"] for c in conditions if c["type"] == "mechanical"}
        if objective:
            required.add(objective["summary_id"])
        if required:
            await asyncio.to_thread(_check_references, reader, rubric, required, errors)
    if errors:
        raise Refused(errors)
    return {
        "start": start.id if start else None,
        "donor": donor.id if donor else None,
        "references": refs,
        "goal": goal,
        "scope": scope,
        "context": context,
        "first_idea": idea,
        "max_tries": max_tries,
        "seconds": seconds,
        "inputs": inputs,
        "execution_inputs": execution_inputs,
        "controls": copy.deepcopy(controls),
        "samples": samples,
        "work_limits": work_limits,
        "rubric": rubric,
        "objective": objective,
        "conditions": conditions,
    }


def extend(rubric: dict[str, Any], proposal: dict[str, Any]) -> dict[str, Any]:
    """Add a proposal's ``add_questions`` and ``add_summaries`` to ``rubric`` under new names."""
    errors: Errors = []
    adds: dict[str, list[Any]] = {}
    for kind in ("questions", "summaries"):
        value = _get(proposal, f"add_{kind}", [])
        if not isinstance(value, list):
            _err(errors, f"add_{kind}", "must be a list")
            value = []
        adds[kind] = value
    base = {k: len(rubric.get(k, [])) for k in adds}
    merged = {k: [*copy.deepcopy(rubric.get(k, [])), *adds[k]] for k in adds}
    result = validate_rubric(merged, "rubric", errors) if not errors else {}

    def field(e: dict[str, str]) -> dict[str, str]:
        m = re.match(r"rubric\.(questions|summaries)\.(\d+)", e["field"])
        if m is None or int(m[2]) < base[m[1]]:
            return e
        at = f"add_{m[1]}.{int(m[2]) - base[m[1]]}"
        return {"field": at + e["field"][m.end() :], "message": e["message"]}

    if errors:
        raise Refused([field(e) for e in errors])
    return result
