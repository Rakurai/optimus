from __future__ import annotations

import math
import re
from dataclasses import dataclass

from clo.core.metrics_envelope import read as read_metrics_envelope
from clo.models.evaluation import ConstraintStatus
from clo.models.experiment import BaselineRecord, ExperimentRecord
from clo.models.policy import Policy


@dataclass
class RawCommit:
    sha: str
    message: str


_TRAILER_RE = re.compile(r"^(CLO-[\w-]+):\s*(.+)$")
_SECTION_RE = re.compile(r"^(Hypothesis|Result|Lesson):\s*$")
_ESCAPED_RE = re.compile(r"^(\\+)((?:Hypothesis|Result|Lesson):\s*)$")
_SECTION_ORDER = ("Hypothesis", "Result", "Lesson")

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
    hypothesis or lesson reads back exactly as written.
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

    Returns ``None`` for a message whose ``CLO-Outcome`` trailer is not ``measured`` or
    ``abandoned``: it is not an experiment commit of the current format.
    """
    parts = _split(message)
    trailers = _trailer_values(parts.trailers)
    outcome = trailers.get("CLO-Outcome")
    if outcome not in {"measured", "abandoned"}:
        return None

    sections = _sections(parts.narrative)
    metrics = read_metrics_envelope(parts.after)
    metrics_before, metrics_after = metrics if metrics is not None else ({}, {})

    return ExperimentRecord(
        run_id=trailers.get("CLO-Run", ""),
        experiment_id=trailers.get("CLO-Experiment", ""),
        outcome=outcome,
        hypothesis=sections.get("Hypothesis", ""),
        metrics_before=metrics_before,
        metrics_after=metrics_after,
        lesson=sections.get("Lesson", ""),
        primary_metric=trailers.get("CLO-Primary-Metric", ""),
        primary_before=_parse_float(trailers.get("CLO-Primary-Before", "N/A")),
        primary_after=_parse_float(trailers.get("CLO-Primary-After", "N/A")),
        commit_sha=sha,
        abandon_reason=trailers.get("CLO-Abandoned", ""),
        abandon_attempts=_parse_int(trailers.get("CLO-Attempts")) or 0,
        check_retries=_parse_int(trailers.get("CLO-Check-Retries")),
        repairs=_parse_int(trailers.get("CLO-Repairs")),
        measured_parent=trailers.get("CLO-Measured-Parent"),
        output_subpath=trailers.get("CLO-Output-Dir", ""),
        schema_version=_parse_int(trailers.get("CLO-Schema")),
        constraints=_constraints(parts.trailers),
        evidence_ref=trailers.get("CLO-Evidence"),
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


def _is_baseline(commit: RawCommit) -> bool:
    return _trailer_values(_split(commit.message).trailers).get("CLO-Baseline") == "measured"


def own_run_commits(raw_commits: list[RawCommit]) -> list[RawCommit]:
    """The commits from the run's own baseline to the tip, oldest first.

    A run starts from a checkout that may descend from other runs, so commits below its baseline
    belong to them. A history cut inside the run has no baseline and is returned whole.
    """
    for index in range(len(raw_commits) - 1, -1, -1):
        if _is_baseline(raw_commits[index]):
            return raw_commits[index:]
    return raw_commits


def derive_baseline(raw_commits: list[RawCommit]) -> BaselineRecord | None:
    """Read the ``CLO-Baseline: measured`` commit, or None when the branch has none."""
    for commit in raw_commits:
        parts = _split(commit.message)
        trailers = _trailer_values(parts.trailers)
        if trailers.get("CLO-Baseline") != "measured":
            continue
        envelope = read_metrics_envelope(parts.after)
        return BaselineRecord(
            run_id=trailers.get("CLO-Run", ""),
            primary_metric=trailers.get("CLO-Primary-Metric", ""),
            primary_score=_parse_float(trailers.get("CLO-Primary-After", "")),
            metrics=envelope[1] if envelope is not None else {},
            commit_sha=commit.sha,
            constraints=_constraints(parts.trailers),
            evidence_ref=trailers.get("CLO-Evidence"),
        )
    return None


@dataclass(frozen=True)
class Comparison:
    """The measurement a new experiment is compared with, read from one record."""

    commit_sha: str
    primary: float
    metrics: dict[str, float]
    constraints: dict[str, ConstraintStatus]


def derive_comparison(history: list[ExperimentRecord], baseline: BaselineRecord) -> Comparison:
    """The latest eligible measurement with a usable score, else the measured baseline.

    Abandoned markers, ineligible results and results without a usable primary score are never the
    comparison. ``0.0`` is a score. A baseline without a usable score cannot seed one.
    """
    for exp in reversed(history):
        if exp.eligible and exp.primary_after is not None:
            return Comparison(exp.commit_sha, exp.primary_after, exp.metrics_after, exp.constraints)
    if baseline.primary_score is None:
        raise ValueError(f"Baseline {baseline.commit_sha} has no usable primary score")
    return Comparison(
        baseline.commit_sha, baseline.primary_score, baseline.metrics, baseline.constraints
    )


def derive_experiment_log(raw_commits: list[RawCommit]) -> list[ExperimentRecord]:
    records: list[ExperimentRecord] = []
    for commit in raw_commits:
        record = parse_commit_message(commit.message, sha=commit.sha)
        if record is not None:
            records.append(record)
    return records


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


@dataclass(frozen=True)
class NoImprovement:
    """No experiment strictly beat the baseline, so nothing is applied.

    ``best`` and ``best_score`` describe the best eligible measurement when one
    exists, and are ``None`` when there is none. ``detail`` names why nothing was applied.
    """

    baseline_score: float
    best: ExperimentRecord | None
    best_score: float | None
    detail: str = ""


def derive_apply_target(
    history: list[ExperimentRecord],
    baseline: BaselineRecord | None,
    policy: Policy,
) -> ExperimentRecord | NoImprovement | None:
    """Select the experiment ``clo apply`` installs, with the baseline as a candidate.

    Returns ``None`` when the branch has no baseline record (or its score is
    unknown), so the caller can refuse. Otherwise returns the best eligible
    measurement when the baseline is ineligible, or when it is strictly
    better than the baseline score under the objective direction, with no
    ``improvement_epsilon``; a tie or regression returns ``NoImprovement``. ``0.0``
    is a score.
    """
    if baseline is None or baseline.primary_score is None:
        return None
    best = derive_best_experiment(history, policy)
    best_score = best.primary_after if best is not None else None
    direction = policy.objective.direction.value
    if best is not None and best_score is not None and (
        not baseline.eligible or _is_better(best_score, baseline.primary_score, direction)
    ):
        return best
    ineligible = [e.experiment_id for e in history if e.outcome == "measured" and not e.eligible]
    if ineligible:
        detail = (
            "No feasible experiment improved on the baseline; infeasible experiments "
            f"(a constraint not passed) are not installed: {', '.join(ineligible)}."
        )
    else:
        detail = "No experiment improved on the baseline."
    if not baseline.eligible:
        detail += " The baseline is infeasible and no feasible experiment exists."
    return NoImprovement(
        baseline_score=baseline.primary_score, best=best, best_score=best_score, detail=detail
    )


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
