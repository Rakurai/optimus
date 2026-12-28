from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from clo.core.metrics_envelope import read as read_metrics_envelope
from clo.models.evaluation import ConstraintStatus
from clo.models.experiment import ExperimentRecord
from clo.models.policy import Policy


@dataclass
class RawCommit:
    sha: str
    message: str


_TRAILER_RE = re.compile(r"^(CLO-[\w-]+):\s*(.+)$")
_SECTION_RE = re.compile(r"^(Request|Hypothesis|Result|Lesson|Feedback|Cause):\s*$")
_ESCAPED_RE = re.compile(r"^(\\+)((?:Request|Hypothesis|Result|Lesson|Feedback):\s*)$")
_SECTION_ORDER = ("Request", "Hypothesis", "Result", "Lesson", "Feedback", "Cause")

_CONSTRAINT_STATUSES: frozenset[str] = frozenset({"passed", "failed", "unverified"})
_CONSTRAINT_PREFIX = "CLO-Constraint:"


@dataclass(frozen=True)
class _Message:
    narrative: list[str]
    trailers: list[str]
    after: str


def escape_narrative(text: str) -> str:
    """Prefix each line that reads as a section header, or as an escaped one, with a backslash.

    Other text is unchanged. ``_sections`` removes one backslash from such a line, so any
    request, hypothesis or lesson reads back exactly as written.
    """
    return "\n".join(
        "\\" + line if _SECTION_RE.match(line) or _ESCAPED_RE.match(line) else line
        for line in text.split("\n")
    )


def _split(message: str) -> _Message:
    """Split a commit message into narrative, trailers and the text after the trailers.

    The trailers are the last paragraph made only of ``CLO-`` lines, so a line a hypothesis or
    lesson happens to share with that format is narrative, not a record field.
    """
    lines = message.splitlines()
    index = len(lines)
    while index > 1:
        while index > 1 and not lines[index - 1].strip():
            index -= 1
        stop = index
        while index > 1 and lines[index - 1].strip():
            index -= 1
        paragraph = lines[index:stop]
        if paragraph and all(_TRAILER_RE.match(line) for line in paragraph):
            return _Message(lines[1:index], paragraph, "\n".join(lines[stop:]))
    return _Message(lines[1:], [], "")


def _trailer_values(trailers: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in trailers:
        match = _TRAILER_RE.match(line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def _constraints(trailers: list[str]) -> dict[str, ConstraintStatus]:
    constraints: dict[str, ConstraintStatus] = {}
    for line in trailers:
        if not line.startswith(_CONSTRAINT_PREFIX):
            continue
        name, separator, status = line.removeprefix(_CONSTRAINT_PREFIX).strip().partition("=")
        name, status = name.strip(), status.strip()
        if not separator or not name:
            continue
        constraints[name] = status if status in _CONSTRAINT_STATUSES else "unverified"  # type: ignore[assignment]
    return constraints


def _sections(narrative: list[str]) -> dict[str, str]:
    """The prose sections in their written order; a header line out of order is section text."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in narrative:
        match = _SECTION_RE.match(line)
        if match and (
            current is None or _SECTION_ORDER.index(match.group(1)) > _SECTION_ORDER.index(current)
        ):
            current = match.group(1)
            sections[current] = []
        elif current is not None:
            escaped = _ESCAPED_RE.match(line)
            sections[current].append(line[1:] if escaped else line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def parse_commit_message(message: str, *, sha: str = "") -> ExperimentRecord | None:
    """Parse a CLO experiment commit message.

    Returns ``None`` for a message whose ``CLO-Outcome`` trailer is not ``measured``, ``unscored``
    or ``abandoned``: it is not a card.
    """
    parts = _split(message)
    trailers = _trailer_values(parts.trailers)
    outcome = trailers.get("CLO-Outcome")
    if outcome not in {"measured", "unscored", "abandoned"}:
        return None

    sections = _sections(parts.narrative)
    metrics = read_metrics_envelope(parts.after)
    metrics_after = metrics[1] if metrics is not None else {}

    return ExperimentRecord(
        run_id=trailers.get("CLO-Run", ""),
        experiment_id=trailers.get("CLO-Experiment", ""),
        outcome=outcome,
        request=sections.get("Request", ""),
        hypothesis=sections.get("Hypothesis", ""),
        metrics_after=metrics_after,
        lesson=sections.get("Lesson", ""),
        evaluator_feedback=sections.get("Feedback", ""),
        abandon_cause=sections.get("Cause", ""),
        primary_metric=trailers.get("CLO-Primary-Metric", ""),
        primary_after=_parse_float(trailers.get("CLO-Primary-After", "N/A")),
        commit_sha=sha,
        abandon_reason=trailers.get("CLO-Abandoned", ""),
        abandon_attempts=_parse_int(trailers.get("CLO-Attempts")) or 0,
        check_retries=_parse_int(trailers.get("CLO-Check-Retries")),
        repairs=_parse_int(trailers.get("CLO-Repairs")),
        output_subpath=trailers.get("CLO-Output-Dir", ""),
        constraints=_constraints(parts.trailers),
        evidence_ref=trailers.get("CLO-Evidence"),
        goal=trailers.get("CLO-Goal", ""),
    )


def _parse_float(value: str) -> float | None:
    """A recorded score, or ``None`` when it is absent, malformed or not finite."""
    try:
        score = float(value)
    except (ValueError, TypeError):
        return None
    return score if math.isfinite(score) else None


def _parse_int(value: str | None) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return None


def derive_experiment_log(raw_commits: list[RawCommit]) -> list[ExperimentRecord]:
    records: list[ExperimentRecord] = []
    for commit in raw_commits:
        record = parse_commit_message(commit.message, sha=commit.sha)
        if record is not None:
            records.append(record)
    return records


def recent_cards(raw_newest_first: Iterable[RawCommit], count: int) -> list[ExperimentRecord]:
    """The latest ``count`` cards, oldest first, skipping commits that are not cards."""
    cards: list[ExperimentRecord] = []
    for commit in raw_newest_first:
        record = parse_commit_message(commit.message, sha=commit.sha)
        if record is not None:
            cards.append(record)
            if len(cards) == count:
                break
    return cards[::-1]


def goal_history(raw_newest_first: Iterable[RawCommit], goal: str) -> list[ExperimentRecord]:
    """The unbroken run of experiment tries at the tip whose ``CLO-Goal`` is ``goal``, oldest first.

    The first commit that is another goal's try, a change or not a card ends it.
    """
    tries: list[ExperimentRecord] = []
    for commit in raw_newest_first:
        record = parse_commit_message(commit.message, sha=commit.sha)
        if record is None or record.goal != goal:
            break
        tries.append(record)
    return tries[::-1]


def derive_best_experiment(
    experiments: list[ExperimentRecord], policy: Policy
) -> ExperimentRecord | None:
    """Derive the best eligible experiment from history at read time.

    Constraints decide eligibility before score: an experiment with any constraint not ``passed``
    is never a candidate, whatever its score. A result without a score is never a candidate.
    """
    direction = policy.objective.direction.value

    best: ExperimentRecord | None = None
    best_value: float | None = None

    for exp in experiments:
        if not exp.eligible or exp.primary_after is None:
            continue
        if best_value is None or _is_better(exp.primary_after, best_value, direction):
            best = exp
            best_value = exp.primary_after

    return best


def derive_stall_count(experiments: list[ExperimentRecord], policy: Policy) -> int:
    """Count consecutive non-improving committed iterations.

    An ineligible or unscored result never improves, so it counts as a stall; abandons are invisible
    to the stall counter.
    When ``policy.stop_conditions.improvement_epsilon`` is set, an iteration
    only resets the stall if it beats the running best by at least that
    delta — a metric crawl below epsilon reads as a plateau.
    """
    direction = policy.objective.direction.value
    epsilon = policy.stop_conditions.improvement_epsilon

    best_value: float | None = None
    stall = 0

    for exp in experiments:
        if exp.outcome == "abandoned":
            continue
        if exp.primary_after is None or not exp.eligible:
            stall += 1
            continue
        if best_value is None or _is_better(exp.primary_after, best_value, direction, epsilon):
            best_value = exp.primary_after
            stall = 0
        else:
            stall += 1

    return stall


def _is_better(
    candidate: float,
    current_best: float,
    direction: str,
    epsilon: float | None = None,
) -> bool:
    """True if ``candidate`` improves on ``current_best`` in ``direction``.

    With ``epsilon`` set, the improvement must clear that magnitude to
    count — a sub-epsilon move is treated as no improvement.
    """
    margin = epsilon or 0.0
    if direction == "maximize":
        return candidate > current_best + margin
    return candidate < current_best - margin
