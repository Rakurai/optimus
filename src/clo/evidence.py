"""Evidence from Loam answers and assessment of one completed try (Contract 4, section 4).

Everything is a plain JSON dict. Loam's reader supplies the deterministic reductions.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loam.media import inference_image, still_type, text_file
from loam.models import Output, Rubric, Subject
from loam.reader import Reader, ReaderError

_COMPARE: dict[str, Callable[[float, float], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
    "eq": operator.eq,
    "ne": operator.ne,
}
_RESULTS = ("met", "unmet", "inconclusive")


def subjects_for_run(reader: Reader, run_id: str, scope: str) -> list[Subject]:
    run = reader.run(run_id)
    if scope == "run":
        return [Subject(kind="run", id=run.id)]
    if scope == "sample":
        return [Subject(kind="sample", id=s.id) for s in run.samples]
    return [Subject(kind="output", id=o.id) for o in run.outputs]


def evidence(
    root: Path, rubric: dict[str, Any], run_id: str, observations: list[str]
) -> list[dict[str, Any]]:
    """One Evidence per summary, then one per question that no summary reduces."""
    reader = Reader(root, snapshot=True)
    rub = Rubric.model_validate(rubric)
    out: list[dict[str, Any]] = []
    for sdef in rub.summaries:
        qdef = next((q for q in rub.questions if q.id == sdef.question), None)
        if qdef is None:
            continue
        subjects = subjects_for_run(reader, run_id, qdef.scope)
        picked = reader.latest(qdef, subjects, observations=observations)
        done = reader.summarize(rub, sdef.id, subjects, [a.id for a in picked])
        item = done.model_dump(mode="json", exclude={"summary", "question"})
        item.update(
            summary_id=sdef.id,
            question=qdef.model_dump(mode="json"),
            summary=sdef.model_dump(mode="json"),
        )
        out.append(item)
    reduced = {s.question for s in rub.summaries}
    for qdef in rub.questions:
        if qdef.id in reduced:
            continue
        subjects = subjects_for_run(reader, run_id, qdef.scope)
        picked = reader.latest(qdef, subjects, observations=observations)
        out.append(
            {
                "question": qdef.model_dump(mode="json"),
                "summary": None,
                "subjects": [s.model_dump(mode="json") for s in subjects],
                "answer_ids": [a.id for a in picked],
                "contributing_ids": [a.id for a in picked],
                "total": len(subjects),
                "available": len(picked),
                "missing": len(subjects) - len(picked),
                "value": [a.value for a in picked],
            }
        )
    return out


def _find(items: list[dict[str, Any]], summary_id: str) -> dict[str, Any] | None:
    return next((e for e in items if e.get("summary_id") == summary_id), None)


def _coverage(item: dict[str, Any]) -> str:
    return f"{item.get('available', 0)} of {item.get('total', 0)} subjects"


def _relative_problem(condition: dict[str, Any], base: dict[str, Any] | None) -> str | None:
    sid, relative = condition["summary_id"], condition["relative"]
    if base is None:
        return f"The baseline has no summary '{sid}' for the {relative} comparison."
    if base["value"] is None:
        return f"The baseline summary '{sid}' is unavailable."
    if base["missing"]:
        return f"The baseline summary '{sid}' is incomplete: {_coverage(base)} answered."
    if relative != "difference" and base["value"] == 0:
        return f"The {relative} of summary '{sid}' is undefined: the baseline value is zero."
    return None


def baseline_error(mandate: dict[str, Any], baseline: list[dict[str, Any]]) -> str | None:
    """Why a relative condition cannot be compared with the baseline, if any cannot.

    Only the summaries a relative condition needs must be complete. Other
    questions may stay partly unanswered.
    """
    for c in mandate.get("conditions", []):
        if c.get("type") == "mechanical" and c.get("relative"):
            problem = _relative_problem(c, _find(baseline, c["summary_id"]))
            if problem:
                return problem
    return None


def _compared(value: float, base: float, relative: str | None) -> float:
    if relative == "difference":
        return value - base
    if relative == "fractional_reduction":
        return (base - value) / base
    if relative == "fractional_increase":
        return (value - base) / base
    return value


def _mechanical(
    c: dict[str, Any], items: list[dict[str, Any]], baseline: list[dict[str, Any]]
) -> dict[str, Any]:
    sid, relative = c["summary_id"], c.get("relative")
    got = _find(items, sid)
    if got is None or got["value"] is None:
        return {
            "result": "inconclusive",
            "evidence": got,
            "rationale": f"Summary '{sid}' has no value.",
        }
    ev = dict(got)
    value = float(got["value"])
    shown = f"summary '{sid}' = {value:g}"
    base = _find(baseline, sid) if relative else None
    if relative:
        problem = _relative_problem(c, base)
        if problem or base is None:
            return {"result": "inconclusive", "evidence": ev, "rationale": problem}
    if got["missing"]:
        rationale = f"{shown}. Coverage incomplete: {_coverage(got)} answered."
        return {"result": "inconclusive", "evidence": ev, "rationale": rationale}
    if relative and base is not None:
        b = float(base["value"])
        value = _compared(value, b, relative)
        ev["baseline_value"] = base["value"]
        shown += f", baseline {b:g}, {relative} = {value:g}"
    ev["comparison"] = {
        "basis": relative or "absolute",
        "value": value,
        "comparator": c["comparator"],
        "threshold": c["threshold"],
    }
    rationale = f"{shown}; needs {c['comparator']} {c['threshold']:g}."
    result = "met" if _COMPARE[c["comparator"]](value, c["threshold"]) else "unmet"
    return {"result": result, "evidence": ev, "rationale": rationale}


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(v for v in value if isinstance(v, str) and v))


def _interpretive(
    c: dict[str, Any],
    given: list[dict[str, Any]],
    known_answers: set[str],
    scope_files: set[str],
) -> dict[str, Any]:
    """One judgment of an interpretive condition, checked against the evidence in scope.

    Success needs a stated reason and at least one citation, all of which must
    resolve to the try's answers or files. A negative finding stands even when
    its citations do not resolve; the unresolved ones are dropped and reported.
    """
    if not given:
        return {"result": "inconclusive", "evidence": None, "rationale": "No judgment was given."}
    if len(given) > 1:
        note = f"{len(given)} judgments were given for this condition; exactly one is required."
        return {"result": "inconclusive", "evidence": None, "rationale": note}
    judgment = given[0]
    result = judgment.get("result")
    if result not in _RESULTS:
        return {"result": "inconclusive", "evidence": None, "rationale": "The judgment is invalid."}
    files = _strings(judgment.get("files"))
    answers = _strings(judgment.get("answer_ids"))
    stray = [f for f in files if f not in scope_files] + [
        a for a in answers if a not in known_answers
    ]
    files = [f for f in files if f in scope_files]
    answers = [a for a in answers if a in known_answers]
    given_reason = judgment.get("rationale")
    rationale = given_reason.strip() if isinstance(given_reason, str) else ""
    has_reason = bool(rationale)
    if stray:
        rationale += f" Citations outside the evidence in scope were ignored: {', '.join(stray)}."
    if result == "met":
        why = (
            "gives no reason"
            if not has_reason
            else "has unresolved citations"
            if stray
            else "cites no evidence in scope"
            if not (files or answers)
            else None
        )
        if why:
            note = f"A success judgment that {why} is insufficient. {rationale}".strip()
            return {"result": "inconclusive", "evidence": None, "rationale": note}
    cited = {
        "question": None,
        "summary": None,
        "subjects": [],
        "answer_ids": answers,
        "contributing_ids": answers,
        "total": 0,
        "available": 0,
        "missing": 0,
        "value": None,
        "files": files,
        "reference": c.get("reference"),
    }
    return {"result": result, "evidence": cited, "rationale": rationale or "No reason was given."}


def assess(
    mandate: dict[str, Any],
    evidence: list[dict[str, Any]],
    baseline: list[dict[str, Any]],
    interpretation: dict[str, Any],
) -> dict[str, Any]:
    """Assess one completed try against every condition of the mandate."""
    conditions = mandate.get("conditions", [])
    judgments: dict[int, list[dict[str, Any]]] = {}
    for j in interpretation.get("judgments", []):
        index = j.get("condition") if isinstance(j, dict) else None
        if isinstance(index, int) and not isinstance(index, bool):
            judgments.setdefault(index, []).append(j)
    known_answers = {
        a for e in evidence for a in e.get("contributing_ids", e.get("answer_ids", []))
    }
    scope_files = set(_strings(interpretation.get("scope_files")))
    results: list[dict[str, Any]] = []
    cited: list[dict[str, Any]] = list(evidence)
    for i, c in enumerate(conditions):
        if c["type"] == "mechanical":
            part = _mechanical(c, evidence, baseline)
        else:
            part = _interpretive(c, judgments.get(i, []), known_answers, scope_files)
        if part["evidence"] is not None and part["evidence"].get("summary") is None:
            cited.append(part["evidence"])
        results.append({"condition": i, **part})
    results_set = {r["result"] for r in results}
    verdict = (
        None
        if not results
        else "unmet"
        if "unmet" in results_set
        else "inconclusive"
        if "inconclusive" in results_set
        else "met"
    )
    objective = None
    if mandate.get("objective"):
        obj = mandate["objective"]
        got = _find(evidence, obj["summary_id"])
        base = _find(baseline, obj["summary_id"])
        objective = {
            "summary_id": obj["summary_id"],
            "sense": obj["sense"],
            "value": got["value"] if got else None,
            "baseline_value": base["value"] if base else None,
        }
    reason = interpretation.get("reason", "Assessment of a completed try.")
    stray = sorted(
        i
        for i in judgments
        if not (0 <= i < len(conditions) and conditions[i]["type"] == "interpretive")
    )
    if stray:
        reason += f" Judgments for conditions that are not interpretive were ignored: {stray}."
        if verdict == "met" and any(c["type"] == "interpretive" for c in conditions):
            verdict = "inconclusive"
    return {
        "at": datetime.now(UTC).isoformat(),
        "reason": reason,
        "lesson": interpretation.get("lesson"),
        "objective": objective,
        "conditions": results,
        "evidence": cited,
        "verdict": verdict,
        "rationale": " ".join(f"[{r['condition']}] {r['rationale']}" for r in results),
    }


def available_outputs(reader: Reader, run_id: str) -> dict[str, Output]:
    """Available recorded outputs keyed by subject ID, in run order."""
    files = reader.files(run_id)
    missing = set(files.missing)
    return {o.id: o for o in files.recorded if o.id not in missing}


def retained_path(reader: Reader, relative: str) -> Path:
    """A project record grants access to its own path, never a redirected target."""
    resolved = Path(reader.resolve(relative).absolute)
    if resolved != reader.root / relative:
        raise FileNotFoundError(relative)
    return resolved


def artifact_files(reader: Reader, artifact: str) -> list[str]:
    """Only expose files inside the retained artifact, including for directory captures."""
    try:
        root = retained_path(reader, artifact)
        if root.is_file():
            return [artifact]
        if not root.is_dir():
            return []
    except (ReaderError, OSError):
        return []
    files = []
    for entry in root.rglob("*"):
        relative = entry.relative_to(reader.root).as_posix()
        try:
            if retained_path(reader, relative).is_file():
                files.append(relative)
        except (ReaderError, OSError):
            continue
    return files


def unsupported_media(media_type: str) -> bool:
    return media_type.lower().startswith(("video/", "audio/"))


INSPECTION_LIMIT = 5 * 1024 * 1024


def inspection(path: Path, media_type: str = "") -> tuple[str, bytes | None] | None:
    """Classify bounded content for both tool reads and file citations."""
    if unsupported_media(media_type):
        return None
    try:
        if not path.is_file() or path.stat().st_size > INSPECTION_LIMIT:
            return None
        if mime := still_type(path):
            if mime == "image/webp":
                content, mime = inference_image(path.read_bytes(), mime)
                return (mime, content) if len(content) <= INSPECTION_LIMIT else None
            return mime, None
        if not media_type.startswith("image/") and text_file(path):
            return "text/plain", None
    except (OSError, ValueError):
        pass
    return None


def scope_files(reader: Reader, run_id: str) -> list[str]:
    """Only inspectable evidence from the assessed run and its own artifact."""
    run = reader.run(run_id)
    change = reader.change(run.change)
    candidates = {o.path: o.media_type for o in available_outputs(reader, run_id).values()}
    if change.artifact:
        for path in artifact_files(reader, change.artifact):
            candidates.setdefault(path, "")
    return [p for p, mime in candidates.items() if inspection(reader.root / p, mime)]
