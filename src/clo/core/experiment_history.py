from __future__ import annotations

import re
from dataclasses import dataclass

from clo.models.experiment import ExperimentRecord
from clo.models.policy import Policy


@dataclass
class RawCommit:
    sha: str
    message: str


_TRAILER_RE = re.compile(r"^(CLO-[\w-]+):\s*(.+)$")
_SECTION_RE = re.compile(r"^(Hypothesis|Change|Result|Lesson):\s*$")
_METRIC_LINE_RE = re.compile(r"^([\w_]+):\s*([\d.]+(?:e[+-]?\d+)?)\s*→\s*([\d.]+(?:e[+-]?\d+)?)$")


def parse_commit_message(message: str, *, sha: str = "") -> ExperimentRecord:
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

    run_id = trailers.get("CLO-Run", "")
    experiment_id = trailers.get("CLO-Experiment", "")
    passed_str = trailers.get("CLO-Passed", "false")
    primary_metric = trailers.get("CLO-Primary-Metric", "")
    primary_before_str = trailers.get("CLO-Primary-Before", "N/A")
    primary_after_str = trailers.get("CLO-Primary-After", "N/A")

    passed = passed_str.lower() == "true"
    primary_before = _parse_float(primary_before_str)
    primary_after = _parse_float(primary_after_str)

    hypothesis = "\n".join(sections.get("Hypothesis", [])).strip()
    change_description = "\n".join(sections.get("Change", [])).strip()
    lesson = "\n".join(sections.get("Lesson", [])).strip()

    metrics_before, metrics_after = _parse_result_section(sections.get("Result", []))

    return ExperimentRecord(
        run_id=run_id,
        experiment_id=experiment_id,
        passed=passed,
        hypothesis=hypothesis,
        change_description=change_description,
        metrics_before=metrics_before,
        metrics_after=metrics_after,
        lesson=lesson,
        primary_metric=primary_metric,
        primary_before=primary_before,
        primary_after=primary_after,
        commit_sha=sha,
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


def derive_experiment_log(raw_commits: list[RawCommit]) -> list[ExperimentRecord]:
    records: list[ExperimentRecord] = []
    for commit in raw_commits:
        if "CLO-Run:" not in commit.message:
            continue
        records.append(parse_commit_message(commit.message, sha=commit.sha))
    return records


def derive_best_experiment(
    experiments: list[ExperimentRecord], policy: Policy
) -> ExperimentRecord | None:
    direction = policy.objective.direction.value
    constraints = policy.constraints

    best: ExperimentRecord | None = None
    best_value: float | None = None

    for exp in experiments:
        if not exp.passed:
            continue
        if exp.primary_after is None:
            continue
        if not _satisfies_constraints(exp.metrics_after, constraints):
            continue
        if best_value is None or _is_better(exp.primary_after, best_value, direction):
            best = exp
            best_value = exp.primary_after

    return best


def derive_stall_count(experiments: list[ExperimentRecord], policy: Policy) -> int:
    direction = policy.objective.direction.value
    constraints = policy.constraints

    best_value: float | None = None
    stall = 0

    for exp in experiments:
        if not exp.passed or exp.primary_after is None:
            stall += 1
            continue
        if not _satisfies_constraints(exp.metrics_after, constraints):
            stall += 1
            continue
        if best_value is None or _is_better(exp.primary_after, best_value, direction):
            best_value = exp.primary_after
            stall = 0
        else:
            stall += 1

    return stall


def _satisfies_constraints(metrics: dict[str, float], constraints: dict[str, float]) -> bool:
    for metric_name, threshold in constraints.items():
        value = metrics.get(metric_name)
        if value is None:
            continue
        if value > threshold:
            return False
    return True


def _is_better(candidate: float, current_best: float, direction: str) -> bool:
    if direction == "maximize":
        return candidate > current_best
    return candidate < current_best
