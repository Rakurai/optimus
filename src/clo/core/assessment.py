"""Target assessment: mechanical comparison, interpretive evaluation and their combination."""

from __future__ import annotations

import json
import operator
import os
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from clo.core import activity
from clo.core.explorations import Search
from clo.core.forms import LOCAL_ATTEMPTS
from clo.core.iteration_store import read_iteration
from clo.core.project_store import artifact_copy_path
from clo.core.roles import RoleError, commission
from clo.core.transcripts import SessionRef
from clo.models.caller import (
    Assessment,
    Interpretive,
    Iteration,
    Mechanical,
    Reduction,
    Run,
    Verdict,
)
from clo.models.plugin import DomainPlugin, GuidanceContext, RoleUsage

_COMPARE: dict[str, Callable[[float, float], bool]] = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
    "eq": operator.eq,
    "ne": operator.ne,
}


class _Judgment(BaseModel):
    index: int
    status: Verdict
    basis: str
    reason: str


def _reduction(reductions: list[Reduction], summary_id: str) -> Reduction | None:
    return next((r for r in reductions if r.summary_id == summary_id), None)


def _undefined(condition: Mechanical, start: Reduction | None) -> str | None:
    """Why the relative comparison against the starting artifact cannot be made, if it cannot."""
    sid = condition.summary_id
    if start is None:
        return (
            f"The starting artifact has no summary '{sid}' for the {condition.relative} comparison."
        )
    if start.value is None:
        return f"The starting artifact's summary '{sid}' is unavailable."
    if condition.relative != "difference" and start.value == 0:
        return (
            f"The {condition.relative} of summary '{sid}' is undefined: the starting value is zero."
        )
    return None


def check_baseline(conditions: list[Mechanical | Interpretive], baseline: Run) -> None:
    """Raise `ValueError` when a relative condition cannot be compared against the baseline."""
    for condition in conditions:
        if isinstance(condition, Mechanical) and condition.relative:
            reason = _undefined(condition, _reduction(baseline.summaries, condition.summary_id))
            if reason:
                raise ValueError(reason)


def _mechanical(condition: Mechanical, card: Iteration, baseline: Run | None) -> Assessment:
    sid = condition.summary_id
    got = _reduction(card.combined, sid)
    if got is None or got.value is None:
        return Assessment(
            condition=condition, status="inconclusive", reason=f"Summary '{sid}' is unavailable."
        )
    value = float(got.value)
    shown = f"summary '{sid}' = {value:g}"
    if condition.relative:
        start = _reduction(baseline.summaries, sid) if baseline else None
        problem = _undefined(condition, start) if baseline else "There is no baseline run."
        if problem:
            return Assessment(condition=condition, status="inconclusive", reason=problem)
        assert start is not None and start.value is not None
        s = float(start.value)
        value = {
            "difference": value - s,
            "fractional_reduction": (s - value) / s if s else 0.0,
            "fractional_increase": (value - s) / s if s else 0.0,
        }[condition.relative]
        shown = f"{shown}, baseline {s:g}, {condition.relative} = {value:g}"
    met = _COMPARE[condition.comparator](value, condition.threshold)
    reason = f"{shown}; needs {condition.comparator} {condition.threshold:g}."
    return Assessment(condition=condition, status="met" if met else "unmet", reason=reason)


def _evidence(root: Path, card: Iteration, search: Search) -> str:
    parts = [f"Try {card.id}: instruction {card.request!r}, reason {card.reason!r}."]
    if card.artifact:
        copy = artifact_copy_path(root, card.id, Path(card.artifact).name)
        parts.append(f"Recorded artifact: {copy}")
    if card.change:
        parts.append(f"Change summary: {card.change.summary}\nDiff:\n{card.change.diff}")
    for run in card.runs:
        parts.append(
            f"Run {run.id} ({run.state}): output directory {run.output_dir}; samples "
            f"{json.dumps([s.model_dump() for s in run.samples], default=str)}; answers "
            f"{json.dumps([a.model_dump() for a in run.answers], default=str)}"
        )
    parts.append(f"Results: {json.dumps([r.model_dump() for r in card.combined], default=str)}")
    if card.lesson:
        parts.append(f"Lesson: {card.lesson}")
    if search.reference:
        parts.append(f"Reference supplied with the exploration: {search.reference}")
    return "\n".join(parts)


def _interpret(
    root: Path,
    search: Search,
    card: Iteration,
    pending: list[tuple[int, Interpretive]],
    plugin: DomainPlugin,
    deadline: float,
    usage: list[RoleUsage],
) -> dict[int, _Judgment]:
    wanted = [
        {"index": i, "condition": c.text, "reference": c.reference or search.reference}
        for i, c in pending
    ]
    references = {c.reference or search.reference for _, c in pending}
    evidence = "\n".join(
        f"Reference {ref}: " + _evidence(root, read_iteration(root, ref), search)
        for ref in references
        if ref
    )
    prompt = (
        f"{evidence}\n"
        f"Judge each interpretive condition on this try of the exploration goal: {search.goal}\n"
        f"{_evidence(root, card, search)}\n"
        "Read the files you need, including any reference path given, and do not edit anything. "
        f"Conditions: {json.dumps(wanted)}\n"
        'Return only a JSON object {"judgments": [{"index": the condition index, "status": '
        '"met" | "unmet" | "inconclusive", "basis": what you examined, "reason": why}]} with '
        "one entry per condition. Use inconclusive when the evidence cannot decide it."
    )
    context = GuidanceContext(project_dir=root, settings=search.controls, operation="optimize")
    integration = os.environ.get("CLO_INTEGRATION_FALLBACK") == "1"
    attempt = 0
    while True:
        activity.check_stop(root)
        if deadline - time.monotonic() <= 0:
            raise TimeoutError("Operation deadline reached")
        fallback = integration and attempt >= LOCAL_ATTEMPTS
        try:
            text, used = commission(
                plugin,
                "evaluator",
                context,
                prompt,
                deadline=deadline,
                session=SessionRef(root, iteration=card.id, exploration=search.id),
                fallback=fallback,
            )
            usage.append(used)
            raw = json.loads(text[text.index("{") : text.rindex("}") + 1])["judgments"]
            found = {j.index: j for j in (_Judgment.model_validate(item) for item in raw)}
            missing = [i for i, _ in pending if i not in found]
            if missing:
                raise ValueError(f"No judgment for condition(s) {missing}.")
            return found
        except (RoleError, ValueError, KeyError, TypeError):
            activity.check_stop(root)
            if not integration or fallback:
                raise
            attempt += 1


def assess(
    root: Path,
    search: Search,
    card: Iteration,
    baseline: Run | None,
    plugin: DomainPlugin,
    deadline: float,
) -> tuple[list[Assessment], Verdict | None, list[RoleUsage]]:
    """Judge every condition on one try; the verdict is `None` without conditions or output.

    Any unmet condition makes the verdict unmet, otherwise any inconclusive one makes it
    inconclusive. A try that did not finish with output is not assessable and yields no judgment.
    """
    usage: list[RoleUsage] = []
    if not search.conditions:
        return [], None, usage
    if not (card.state == "finished" and card.artifact and any(r.file_count for r in card.runs)):
        return [], None, usage

    results: dict[int, Assessment] = {}
    pending: list[tuple[int, Interpretive]] = []
    for i, condition in enumerate(search.conditions):
        if isinstance(condition, Mechanical):
            results[i] = _mechanical(condition, card, baseline)
        else:
            pending.append((i, condition))
    if pending:
        try:
            found = _interpret(root, search, card, pending, plugin, deadline, usage)
        except (RoleError, ValueError, KeyError, TypeError) as exc:
            found = {
                i: _Judgment(index=i, status="inconclusive", basis=card.id, reason=str(exc))
                for i, _ in pending
            }
        for i, condition in pending:
            judgment = found[i]
            results[i] = Assessment(
                condition=condition,
                status=judgment.status,
                reason=f"{judgment.reason} (basis: {judgment.basis})",
            )

    assessments = [results[i] for i in range(len(search.conditions))]
    statuses = {a.status for a in assessments}
    verdict: Verdict = (
        "unmet" if "unmet" in statuses else "inconclusive" if "inconclusive" in statuses else "met"
    )
    return assessments, verdict, usage
