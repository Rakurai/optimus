"""The release seam: the only way feedback reaches an experimenter conversation.

Every turn the loop sends is built here from a typed input. The inputs carry numbers,
statuses, identifiers, Check objections and the adapter's runner-failure description.
``EvaluationResult.details`` is not a field of any input type, so it cannot be forwarded by
accident. :class:`Released` is constructed only in this module.
"""

from __future__ import annotations

from importlib import resources
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from clo.models.conversation import CheckObjection
from clo.models.evaluation import ConstraintStatus

TurnKind = Literal["opening", "check", "repair", "evaluation"]

DIFF_LIMIT = 4000
"""Characters of a prior card's diff the conversation sees."""
FEEDBACK_LIMIT = 4000
"""Characters of the evaluator's written feedback the conversation sees."""


class _Input(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SurfaceItem(_Input):
    """One effective surface entry, as the conversation sees it."""

    id: str
    kind: str
    path: str
    description: str = ""


class PriorExperiment(_Input):
    """A prior experiment projected to what the conversation may learn from."""

    hypothesis: str
    outcome: str
    metrics: dict[str, float] = Field(default_factory=dict)
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    lesson: str = ""
    failure: str = ""
    diff: str = ""
    feedback: str = ""


class OpeningFeedback(_Input):
    kind: Literal["opening"] = "opening"
    primary_metric: str
    direction: str
    instruction: str | None = None
    surface: list[SurfaceItem] = Field(default_factory=list)
    prior_experiments: list[PriorExperiment] = Field(default_factory=list)
    prompt_fragment: str = ""


class CheckFeedback(_Input):
    kind: Literal["check"] = "check"
    objections: list[CheckObjection]


class RepairFeedback(_Input):
    kind: Literal["repair"] = "repair"
    runner_failure: str


class EvaluationFeedback(_Input):
    kind: Literal["evaluation"] = "evaluation"
    metrics: dict[str, float]
    constraints: dict[str, ConstraintStatus] = Field(default_factory=dict)
    evidence_ref: str | None = None
    feedback: str = ""


Feedback = OpeningFeedback | CheckFeedback | RepairFeedback | EvaluationFeedback


class Released(BaseModel):
    """A turn the conversation may receive. Built only by :func:`release`."""

    model_config = ConfigDict(frozen=True)

    kind: TurnKind
    text: str


def _load(name: str) -> str:
    return resources.files("clo.prompts").joinpath(name).read_text(encoding="utf-8")


def _numbers(values: dict[str, float]) -> str:
    return "\n".join(f"- {name}: {value}" for name, value in values.items()) or "- (none)"


def _bounded(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n(cut)"


def _statuses(values: dict[str, ConstraintStatus]) -> str:
    return "\n".join(f"- {name}: {status}" for name, status in values.items()) or "- (none)"


def _opening(f: OpeningFeedback) -> dict[str, str]:
    surface = "\n".join(
        f"- {s.id} (kind {s.kind}, path {s.path})" + (f": {s.description}" if s.description else "")
        for s in f.surface
    )
    prior = "\n\n".join(_card(i, p) for i, p in enumerate(f.prior_experiments, start=1))
    task = (
        _load("task_instruction.md").format_map({"instruction": f.instruction})
        if f.instruction is not None
        else _load("task_experiment.md")
    )
    return {
        "primary_metric": f.primary_metric,
        "direction": f.direction,
        "surface": surface or "- (none)",
        "prior_experiments": prior or "None yet.",
        "prompt_fragment": f.prompt_fragment,
        "task": task,
    }


def _card(index: int, p: PriorExperiment) -> str:
    lines = [
        f"Card {index}: {p.hypothesis or '(no idea recorded)'}",
        f"- outcome: {p.outcome}",
        f"- metrics: {', '.join(f'{k}={v}' for k, v in p.metrics.items()) or 'none'}",
        f"- constraints: {', '.join(f'{k}={v}' for k, v in p.constraints.items()) or 'none'}",
        f"- lesson: {p.lesson or 'none'}",
    ]
    if p.failure:
        lines.append(f"- failure: {p.failure}")
    if p.feedback:
        lines.append(f"- evaluator feedback: {_bounded(p.feedback, FEEDBACK_LIMIT)}")
    if p.diff:
        lines.append(f"- diff:\n{_bounded(p.diff, DIFF_LIMIT)}")
    return "\n".join(lines)


def _check(f: CheckFeedback) -> dict[str, str]:
    return {"objections": "\n".join(f"- [{o.severity}] {o.message}" for o in f.objections)}


def _repair(f: RepairFeedback) -> dict[str, str]:
    return {"runner_failure": f.runner_failure}


def _evaluation(f: EvaluationFeedback) -> dict[str, str]:
    return {
        "metrics": _numbers(f.metrics),
        "constraints": _statuses(f.constraints),
        "evidence_ref": f.evidence_ref or "none",
        "feedback": _bounded(f.feedback, FEEDBACK_LIMIT) if f.feedback else "none",
    }


def release(feedback: Feedback) -> Released:
    """Render one turn for the conversation from typed feedback."""
    if isinstance(feedback, OpeningFeedback):
        values = _opening(feedback)
    elif isinstance(feedback, CheckFeedback):
        values = _check(feedback)
    elif isinstance(feedback, RepairFeedback):
        values = _repair(feedback)
    else:
        values = _evaluation(feedback)
    text = _load(f"turn_{feedback.kind}.md").format_map(values)
    return Released(kind=feedback.kind, text=text)
