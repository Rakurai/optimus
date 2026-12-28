"""The text of each turn the loop sends to an experimenter conversation.

One function per turn kind that has real inputs. Each takes ordinary values and returns the turn
text. The loop passes ``EvaluationResult.details`` to none of them, so it never reaches a prompt.
"""

from __future__ import annotations

from collections.abc import Sequence
from importlib import resources

from clo.models.conversation import CheckObjection
from clo.models.evaluation import ConstraintStatus
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import SurfaceEntry

DIFF_LIMIT = 4000
"""Characters of a prior card's diff the conversation sees."""
FEEDBACK_LIMIT = 4000
"""Characters of the evaluator's written feedback the conversation sees."""


def _load(name: str) -> str:
    return resources.files("clo.prompts").joinpath(name).read_text(encoding="utf-8")


def _numbers(values: dict[str, float]) -> str:
    return "\n".join(f"- {name}: {value}" for name, value in values.items()) or "- (none)"


def _bounded(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n(cut)"


def _statuses(values: dict[str, ConstraintStatus]) -> str:
    return "\n".join(f"- {name}: {status}" for name, status in values.items()) or "- (none)"


def card(index: int, record: ExperimentRecord, diff: str) -> str:
    """One prior experiment as the opening turn shows it; ``diff`` is empty for an abandoned one."""
    lines = [
        f"Card {index}: {record.hypothesis or '(no idea recorded)'}",
        f"- outcome: {record.outcome}",
        f"- metrics: {', '.join(f'{k}={v}' for k, v in record.metrics_after.items()) or 'none'}",
        f"- constraints: {', '.join(f'{k}={v}' for k, v in record.constraints.items()) or 'none'}",
        f"- lesson: {record.lesson or 'none'}",
    ]
    if record.outcome == "abandoned":
        lines.append(f"- failure: {record.abandon_reason} at {record.abandon_stage}")
    if record.evaluator_feedback:
        lines.append(
            f"- evaluator feedback: {_bounded(record.evaluator_feedback, FEEDBACK_LIMIT)}"
        )
    if diff:
        lines.append(f"- diff:\n{_bounded(diff, DIFF_LIMIT)}")
    return "\n".join(lines)


def opening(
    *,
    primary_metric: str,
    direction: str,
    instruction: str | None,
    surface: Sequence[SurfaceEntry],
    cards: Sequence[str],
    prompt_fragment: str,
) -> str:
    """The first turn: the objective, the surface, the prior cards and the task."""
    surface_text = "\n".join(
        f"- {s.id} (kind {s.kind}, path {s.path})" + (f": {s.description}" if s.description else "")
        for s in surface
    )
    task = (
        _load("task_instruction.md").format_map({"instruction": instruction})
        if instruction is not None
        else _load("task_experiment.md")
    )
    return _load("turn_opening.md").format_map(
        {
            "primary_metric": primary_metric,
            "direction": direction,
            "surface": surface_text or "- (none)",
            "prior_experiments": "\n\n".join(cards) or "None yet.",
            "prompt_fragment": prompt_fragment,
            "task": task,
        }
    )


def check(objections: Sequence[CheckObjection]) -> str:
    """The turn that returns the Check stage's objections."""
    text = "\n".join(f"- [{o.severity}] {o.message}" for o in objections)
    return _load("turn_check.md").format_map({"objections": text})


def repair(runner_failure: str) -> str:
    """The turn that returns the runner's failure description."""
    return _load("turn_repair.md").format_map({"runner_failure": runner_failure})


def evaluation(
    *,
    metrics: dict[str, float],
    constraints: dict[str, ConstraintStatus],
    evidence_ref: str | None,
    feedback: str,
) -> str:
    """The turn that returns the measurement."""
    return _load("turn_evaluation.md").format_map(
        {
            "metrics": _numbers(metrics),
            "constraints": _statuses(constraints),
            "evidence_ref": evidence_ref or "none",
            "feedback": _bounded(feedback, FEEDBACK_LIMIT) if feedback else "none",
        }
    )
