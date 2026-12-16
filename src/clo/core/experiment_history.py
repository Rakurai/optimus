from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from clo.core.abandon_envelope import (
    AbandonEnvelopeDecodeError,
    abandon_stage,
    release_envelope,
)
from clo.core.abandon_envelope import read as read_abandon_envelope
from clo.core.metrics_envelope import read as read_metrics_envelope
from clo.models.evaluation import ConstraintStatus
from clo.models.experiment import BaselineRecord, ExperimentRecord
from clo.models.policy import Policy


@dataclass
class RawCommit:
    sha: str
    message: str


_TRAILER_RE = re.compile(r"^(CLO-[\w-]+):\s*(.+)$")
_SECTION_RE = re.compile(r"^(Hypothesis|Change|Result|Lesson):\s*$")
_METRIC_LINE_RE = re.compile(r"^([\w_]+):\s*([\d.]+(?:e[+-]?\d+)?)\s*→\s*([\d.]+(?:e[+-]?\d+)?)$")

_VALID_OUTCOMES: frozenset[str] = frozenset({"success", "revise", "abandoned"})
_CONSTRAINT_STATUSES: frozenset[str] = frozenset({"passed", "failed", "unverified"})
_CONSTRAINT_PREFIX = "CLO-Constraint:"


def read_constraints(message: str) -> dict[str, ConstraintStatus]:
    """Read every ``CLO-Constraint: <name>=<status>`` trailer of a commit message.

    A message without the trailer has no constraints. A status outside the closed set reads as
    ``unverified`` so a damaged trailer can never make a result look feasible; a trailer without
    ``=`` carries no name and is ignored.
    """
    constraints: dict[str, ConstraintStatus] = {}
    for line in message.splitlines()[1:]:
        if not line.startswith(_CONSTRAINT_PREFIX):
            continue
        name, separator, status = line.removeprefix(_CONSTRAINT_PREFIX).strip().partition("=")
        name, status = name.strip(), status.strip()
        if not separator or not name:
            continue
        constraints[name] = status if status in _CONSTRAINT_STATUSES else "unverified"  # type: ignore[assignment]
    return constraints


def parse_commit_message(message: str, *, sha: str = "") -> ExperimentRecord | None:
    """Parse a CLO experiment commit message.

    Returns None for commits carrying the ``CLO-Passed`` trailer instead of
    ``CLO-Outcome``, so callers can skip them cleanly.
    """
    lines = message.splitlines()

    trailers: dict[str, str] = {}
    sections: dict[str, list[str]] = {}
    current_section: str | None = None

    for line in lines[1:]:
        trailer_match = _TRAILER_RE.match(line)
        if trailer_match:
            trailers[trailer_match.group(1)] = trailer_match.group(2)
            current_section = None
            continue

        section_match = _SECTION_RE.match(line)
        if section_match:
            current_section = section_match.group(1)
            sections[current_section] = []
            continue

        if current_section is not None:
            sections.setdefault(current_section, []).append(line)

    # CLO-Passed marks a commit shape this parser does not model — skip it
    if "CLO-Passed" in trailers:
        return None

    run_id = trailers.get("CLO-Run", "")
    experiment_id = trailers.get("CLO-Experiment", "")
    outcome_str = trailers.get("CLO-Outcome", "success")
    primary_metric = trailers.get("CLO-Primary-Metric", "")
    primary_before_str = trailers.get("CLO-Primary-Before", "N/A")
    primary_after_str = trailers.get("CLO-Primary-After", "N/A")
    abandon_reason = trailers.get("CLO-Abandoned", "")
    output_subpath = trailers.get("CLO-Output-Dir", "")
    schema_version = _parse_int(trailers.get("CLO-Schema"))

    outcome: Literal["success", "revise", "abandoned"] = (
        outcome_str if outcome_str in _VALID_OUTCOMES else "success"  # type: ignore[assignment]
    )
    primary_before = _parse_float(primary_before_str)
    primary_after = _parse_float(primary_after_str)

    hypothesis = "\n".join(sections.get("Hypothesis", [])).strip()
    change_description = "\n".join(sections.get("Change", [])).strip()
    lesson = "\n".join(sections.get("Lesson", [])).strip()

    # Prefer the machine-parseable clo-metrics block (full vector); fall back
    # to scraping the human-readable Result: section when it is absent.
    metrics = read_metrics_envelope(message)
    if metrics is not None:
        metrics_before, metrics_after = metrics
    else:
        metrics_before, metrics_after = _parse_result_section(sections.get("Result", []))

    envelope = None
    stage = None
    if outcome == "abandoned":
        stage = abandon_stage(abandon_reason)
        try:
            envelope = release_envelope(read_abandon_envelope(message))
        except AbandonEnvelopeDecodeError:
            # Prose-only abandoned commits without the structured envelope:
            # trailers still tell us the iteration was abandoned and why; the
            # structured payload is simply unavailable.
            envelope = None

    return ExperimentRecord(
        run_id=run_id,
        experiment_id=experiment_id,
        outcome=outcome,
        hypothesis=hypothesis,
        change_description=change_description,
        metrics_before=metrics_before,
        metrics_after=metrics_after,
        lesson=lesson,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        commit_sha=sha,
        abandon_reason=abandon_reason,
        abandon_envelope=envelope,
        abandon_stage=stage,
        measured_parent=trailers.get("CLO-Measured-Parent"),
        output_subpath=output_subpath,
        schema_version=schema_version,
        constraints=read_constraints(message),
        evidence_ref=trailers.get("CLO-Evidence"),
    )


def _parse_result_section(lines: list[str]) -> tuple[dict[str, float], dict[str, float]]:
    before: dict[str, float] = {}
    after: dict[str, float] = {}
    for line in lines:
        m = _METRIC_LINE_RE.match(line.strip())
        if m:
            name = m.group(1)
            before[name] = float(m.group(2))
            after[name] = float(m.group(3))
    return before, after


def _parse_float(value: str) -> float | None:
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _parse_int(value: str | None) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return None


def _is_baseline(message: str) -> bool:
    return any(line.startswith("CLO-Baseline:") for line in message.splitlines()[1:])


def derive_baseline(raw_commits: list[RawCommit]) -> BaselineRecord | None:
    """Read the ``CLO-Baseline: measured`` commit, or None when the branch has none."""
    for commit in raw_commits:
        if not _is_baseline(commit.message):
            continue
        trailers: dict[str, str] = {}
        for line in commit.message.splitlines()[1:]:
            match = _TRAILER_RE.match(line)
            if match:
                trailers[match.group(1)] = match.group(2)
        if trailers.get("CLO-Baseline") != "measured":
            continue
        envelope = read_metrics_envelope(commit.message)
        return BaselineRecord(
            run_id=trailers.get("CLO-Run", ""),
            primary_metric=trailers.get("CLO-Primary-Metric", ""),
            primary_score=_parse_float(trailers.get("CLO-Primary-After", "")),
            metrics=envelope[1] if envelope is not None else {},
            commit_sha=commit.sha,
            constraints=read_constraints(commit.message),
            evidence_ref=trailers.get("CLO-Evidence"),
        )
    return None


def derive_measured_parent(
    history: list[ExperimentRecord], baseline: BaselineRecord | None
) -> tuple[str, float | None] | None:
    """Commit and score of the measured parent: the latest feasible success, else the baseline.

    An infeasible result is not carried forward as the starting tree. ``None`` means no parent is
    known. ``0.0`` is a score and is returned as is.
    """
    for exp in reversed(history):
        if exp.outcome == "success" and exp.feasible:
            return exp.commit_sha, exp.primary_after
    if baseline is None:
        return None
    return baseline.commit_sha, baseline.primary_score


def derive_measured_parent_score(
    history: list[ExperimentRecord], baseline: BaselineRecord | None
) -> float | None:
    """Score of the measured parent (see :func:`derive_measured_parent`)."""
    parent = derive_measured_parent(history, baseline)
    return parent[1] if parent is not None else None


def derive_experiment_log(raw_commits: list[RawCommit]) -> list[ExperimentRecord]:
    records: list[ExperimentRecord] = []
    for commit in raw_commits:
        if "CLO-Run:" not in commit.message or _is_baseline(commit.message):
            continue
        record = parse_commit_message(commit.message, sha=commit.sha)
        if record is not None:
            records.append(record)
    return records


def derive_best_experiment(
    experiments: list[ExperimentRecord],
    policy: Policy,
    *,
    exclude: Callable[[ExperimentRecord], bool] = lambda _: False,
) -> ExperimentRecord | None:
    """Derive the best feasible success experiment from history at read time.

    Constraints decide eligibility before score: an experiment with any constraint not ``passed``
    is never a candidate, whatever its score.

    ``exclude`` is a retraction-predicate seam (PRD #50 F3): candidates for
    which it returns ``True`` are filtered out before selection. The default
    applies no exclusions; the future meta-layer passes a
    predicate backed by the reserved ``refs/notes/clo-retractions`` git-notes
    namespace so a retracted experiment stops being selectable as best
    without mutating its commit.
    """
    direction = policy.objective.direction.value

    best: ExperimentRecord | None = None
    best_value: float | None = None

    for exp in experiments:
        if exp.outcome != "success" or not exp.feasible:
            continue
        if exp.primary_after is None:
            continue
        if exclude(exp):
            continue
        if best_value is None or _is_better(exp.primary_after, best_value, direction):
            best = exp
            best_value = exp.primary_after

    return best


@dataclass(frozen=True)
class NoImprovement:
    """No experiment strictly beat the baseline, so nothing is applied.

    ``best`` and ``best_score`` describe the best feasible comparable success when one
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
    unknown), so the caller can refuse. Otherwise returns the best feasible
    comparable success when the baseline is infeasible, or when it is strictly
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
        not baseline.feasible or _is_better(best_score, baseline.primary_score, direction)
    ):
        return best
    infeasible = [e.experiment_id for e in history if e.outcome == "success" and not e.feasible]
    if infeasible:
        detail = (
            "No feasible experiment improved on the baseline; infeasible experiments "
            f"(a constraint not passed) are not installed: {', '.join(infeasible)}."
        )
    else:
        detail = "No experiment improved on the baseline."
    if not baseline.feasible:
        detail += " The baseline is infeasible and no feasible experiment exists."
    return NoImprovement(
        baseline_score=baseline.primary_score, best=best, best_score=best_score, detail=detail
    )


def derive_stall_count(experiments: list[ExperimentRecord], policy: Policy) -> int:
    """Count consecutive non-improving committed iterations.

    An infeasible result never improves, so it counts as a stall. Revises count as stalls; abandons are invisible to the stall counter.
    When ``policy.stop_conditions.improvement_epsilon`` is set, an iteration
    only resets the stall if it beats the running best by at least that
    delta — a metric crawl below epsilon reads as a plateau (issue #54).
    """
    direction = policy.objective.direction.value
    epsilon = policy.stop_conditions.improvement_epsilon

    best_value: float | None = None
    stall = 0

    for exp in experiments:
        if exp.outcome == "abandoned":
            continue
        if exp.outcome != "success" or exp.primary_after is None or not exp.feasible:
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
    count — a sub-epsilon move is treated as no improvement (issue #54).
    """
    margin = epsilon or 0.0
    if direction == "maximize":
        return candidate > current_best + margin
    return candidate < current_best - margin
