from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from clo.models.experiment import ExperimentRecord
from clo.models.policy import Policy


class GitError(Exception):
    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


def run_git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed: {result.stderr.strip()}",
            returncode=result.returncode,
            stderr=result.stderr.strip(),
        )
    return result.stdout.strip()


def init_repo(path: Path) -> None:
    run_git("init", cwd=path)
    run_git("config", "user.email", "clo@local", cwd=path)
    run_git("config", "user.name", "CLO", cwd=path)


def create_branch(branch: str, *, cwd: Path) -> None:
    run_git("checkout", "-b", branch, cwd=cwd)


def checkout_branch(branch: str, *, cwd: Path) -> None:
    run_git("checkout", branch, cwd=cwd)


def current_branch(*, cwd: Path) -> str:
    return run_git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)


def branch_exists(branch: str, *, cwd: Path) -> bool:
    try:
        run_git("rev-parse", "--verify", f"refs/heads/{branch}", cwd=cwd)
        return True
    except GitError:
        return False


def get_head_sha(*, cwd: Path) -> str:
    return run_git("rev-parse", "HEAD", cwd=cwd)


def get_diff_stat(*, cwd: Path, baseline: str | None = None) -> list[str]:
    if baseline:
        output = run_git("diff", "--name-only", baseline, cwd=cwd)
    else:
        output = run_git("diff", "--name-only", "HEAD", cwd=cwd)
    if not output:
        return []
    return output.splitlines()


def get_commit_diff(sha: str, *, cwd: Path) -> str:
    return run_git("show", "--format=", "--patch", sha, cwd=cwd)


def generate_run_id() -> str:
    now = datetime.now(timezone.utc)
    return f"run-{now.strftime('%Y%m%d-%H%M%S')}"


def experiment_branch_name(run_id: str) -> str:
    return f"clo/experiments/{run_id}"


def commit_experiment(
    *,
    run_id: str,
    experiment_id: str,
    passed: bool,
    hypothesis: str,
    change_description: str,
    primary_metric: str,
    primary_before: float | None,
    primary_after: float | None,
    metrics_before: dict[str, float] | None = None,
    metrics_after: dict[str, float] | None = None,
    lesson: str = "",
    failure_summary: str | None = None,
    cwd: Path,
) -> str:
    subject = f"clo-exp: {hypothesis[:60]}"

    result_lines = []
    if not passed and failure_summary:
        result_lines.append(failure_summary)
    elif metrics_before and metrics_after:
        for key in metrics_after:
            before_val = metrics_before.get(key)
            after_val = metrics_after[key]
            if before_val is not None:
                result_lines.append(f"{key}: {before_val} → {after_val}")
            else:
                result_lines.append(f"{key}: {after_val}")

    primary_after_str = str(primary_after) if primary_after is not None else "N/A"
    primary_before_str = str(primary_before) if primary_before is not None else "N/A"

    body_parts = [
        f"Hypothesis:\n{hypothesis}",
        f"Change:\n{change_description}",
        "Result:\n" + ("\n".join(result_lines) if result_lines else "No metrics."),
    ]
    if lesson:
        body_parts.append(f"Lesson:\n{lesson}")

    trailers = "\n".join(
        [
            f"CLO-Run: {run_id}",
            f"CLO-Experiment: {experiment_id}",
            f"CLO-Passed: {str(passed).lower()}",
            f"CLO-Primary-Metric: {primary_metric}",
            f"CLO-Primary-Before: {primary_before_str}",
            f"CLO-Primary-After: {primary_after_str}",
        ]
    )

    message = f"{subject}\n\n" + "\n\n".join(body_parts) + "\n\n" + trailers

    run_git("add", "-A", cwd=cwd)
    run_git("commit", "--allow-empty", "-m", message, cwd=cwd)
    return get_head_sha(cwd=cwd)


_TRAILER_RE = re.compile(r"^(CLO-[\w-]+):\s*(.+)$")
_SECTION_RE = re.compile(r"^(Hypothesis|Change|Result|Lesson):\s*$")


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


_METRIC_LINE_RE = re.compile(r"^([\w_]+):\s*([\d.]+(?:e[+-]?\d+)?)\s*→\s*([\d.]+(?:e[+-]?\d+)?)$")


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


def get_experiment_log(branch: str, *, cwd: Path) -> list[ExperimentRecord]:
    try:
        output = run_git(
            "log",
            branch,
            "--format=%H%n%B%n---END---",
            "--reverse",
            cwd=cwd,
        )
    except GitError:
        return []

    records: list[ExperimentRecord] = []
    entries = output.split("---END---")
    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue
        lines = entry.splitlines()
        if not lines:
            continue
        sha = lines[0]
        message = "\n".join(lines[1:])
        if "CLO-Run:" not in message:
            continue
        records.append(parse_commit_message(message, sha=sha))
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
