"""Evidence from Loam answers and assessment of one completed try (Contract 4, section 4).

Everything is a plain JSON dict. Loam's reader supplies the deterministic reductions.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loam.models import Answer, Question, Rubric, Subject
from loam.reader import Reader

_COMPARE: dict[str, Callable[[float, float], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
    "eq": operator.eq,
    "ne": operator.ne,
}
_RESULTS = ("met", "unmet", "inconclusive")


def _subjects(reader: Reader, run_id: str, scope: str) -> list[Subject]:
    run = reader.run(run_id)
    if scope == "run":
        return [Subject(kind="run", id=run.id)]
    if scope == "sample":
        return [Subject(kind="sample", id=s.id) for s in run.samples]
    return [Subject(kind="output", id=o.id) for o in run.outputs]


def _latest(
    reader: Reader, question: Question, subjects: list[Subject], observations: list[str]
) -> list[Answer]:
    """Newest available answer per subject, from the named observations only."""
    wanted = set(subjects)
    best: dict[Subject, Answer] = {}
    for oid in dict.fromkeys(observations):
        obs = reader.observation(oid)
        local = {q.id: q for q in obs.rubric.questions}
        for a in obs.answers:
            q = local.get(a.question)
            if q is None or a.subject not in wanted or not reader.match(q, question):
                continue
            if a.value is None or a.unavailable is not None:
                continue
            cur = best.get(a.subject)
            if cur is None or (datetime.fromisoformat(a.at), a.id) > (
                datetime.fromisoformat(cur.at),
                cur.id,
            ):
                best[a.subject] = a
    return [best[s] for s in subjects if s in best]


def evidence(
    root: Path, rubric: dict[str, Any], run_id: str, observations: list[str]
) -> list[dict[str, Any]]:
    """One Evidence per summary, then one per question that no summary reduces."""
    reader = Reader(root)
    rub = Rubric.model_validate(rubric)
    out: list[dict[str, Any]] = []
    for sdef in rub.summaries:
        qdef = next((q for q in rub.questions if q.id == sdef.question), None)
        if qdef is None:
            continue
        subjects = _subjects(reader, run_id, qdef.scope)
        picked = _latest(reader, qdef, subjects, observations)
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
        subjects = _subjects(reader, run_id, qdef.scope)
        picked = _latest(reader, qdef, subjects, observations)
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


def _relative_problem(condition: dict[str, Any], base: dict[str, Any] | None) -> str | None:
    sid, relative = condition["summary_id"], condition["relative"]
    if base is None:
        return f"The baseline has no summary '{sid}' for the {relative} comparison."
    if base["value"] is None:
        return f"The baseline summary '{sid}' is unavailable."
    if relative != "difference" and base["value"] == 0:
        return f"The {relative} of summary '{sid}' is undefined: the baseline value is zero."
    return None


def baseline_error(mandate: dict[str, Any], baseline: list[dict[str, Any]]) -> str | None:
    """Why a relative condition cannot be compared with the baseline, if any cannot."""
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
    if relative:
        base = _find(baseline, sid)
        problem = _relative_problem(c, base)
        if problem or base is None:
            return {"result": "inconclusive", "evidence": ev, "rationale": problem}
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
    if not _COMPARE[c["comparator"]](value, c["threshold"]):
        return {"result": "unmet", "evidence": ev, "rationale": rationale}
    if got["missing"]:
        rationale += f" Coverage incomplete: {got['available']} of {got['total']} subjects."
        return {"result": "inconclusive", "evidence": ev, "rationale": rationale}
    return {"result": "met", "evidence": ev, "rationale": rationale}


def _interpretive(c: dict[str, Any], judgment: dict[str, Any] | None) -> dict[str, Any]:
    if judgment is None or judgment.get("result") not in _RESULTS:
        return {"result": "inconclusive", "evidence": None, "rationale": "No judgment was given."}
    cited = {
        "question": None,
        "summary": None,
        "subjects": [],
        "answer_ids": [],
        "contributing_ids": [],
        "total": 0,
        "available": 0,
        "missing": 0,
        "value": None,
        "files": list(judgment.get("files", [])),
        "reference": c.get("reference"),
    }
    return {"result": judgment["result"], "evidence": cited, "rationale": judgment["rationale"]}


def assess(
    mandate: dict[str, Any],
    evidence: list[dict[str, Any]],
    baseline: list[dict[str, Any]],
    interpretation: dict[str, Any],
) -> dict[str, Any]:
    """Assess one completed try against every condition of the mandate."""
    judgments = {j["condition"]: j for j in interpretation.get("judgments", [])}
    results: list[dict[str, Any]] = []
    cited: list[dict[str, Any]] = list(evidence)
    for i, c in enumerate(mandate.get("conditions", [])):
        if c["type"] == "mechanical":
            part = _mechanical(c, evidence, baseline)
        else:
            part = _interpretive(c, judgments.get(i))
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
    return {
        "at": datetime.now(UTC).isoformat(),
        "reason": interpretation.get("reason", "Assessment of a completed try."),
        "objective": objective,
        "conditions": results,
        "evidence": cited,
        "verdict": verdict,
        "rationale": " ".join(f"[{r['condition']}] {r['rationale']}" for r in results),
    }
