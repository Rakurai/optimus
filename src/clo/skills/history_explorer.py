from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.experiment_history import derive_best_experiment
from clo.core.git_ops import get_commit_diff, get_experiment_log
from clo.models.policy import Policy
from clo.role_runner import SkillSpec
from clo.skills._helper import ScriptEntry, build_skill, build_skill_specs

_DESCRIPTION = (
    "Search and inspect the experiment history stored as git commits. "
    "Use to find past experiments, review metrics trends, and avoid repeating failed approaches."
)
_CONTENT = """\
Explore the git-backed experiment history for this optimization run.

## Scripts

- `search_experiments` — List experiments matching criteria (passed/failed, metric range)
- `get_experiment_details` — Get full details of one experiment by ID
- `get_metrics_trend` — Show how the primary metric changed over experiments
- `get_best_experiment` — Find the best experiment according to policy criteria
"""


def search_experiments(
    branch: str, repo_path: str, passed_only: bool = False, limit: int = 20
) -> str:
    cwd = Path(repo_path)
    experiments = get_experiment_log(branch, cwd=cwd)
    if passed_only:
        experiments = [e for e in experiments if e.outcome == "success"]
    experiments = experiments[-limit:]

    if not experiments:
        return "No experiments found."

    lines = []
    for exp in experiments:
        status = exp.outcome.upper()
        metric_str = (
            f"{exp.primary_metric}={exp.primary_after}" if exp.primary_after is not None else "N/A"
        )
        lines.append(f"[{exp.experiment_id}] {status} | {metric_str} | {exp.hypothesis[:60]}")
    return "\n".join(lines)


def get_experiment_details(branch: str, repo_path: str, experiment_id: str) -> str:
    cwd = Path(repo_path)
    experiments = get_experiment_log(branch, cwd=cwd)
    for exp in experiments:
        if exp.experiment_id == experiment_id:
            diff = ""
            if exp.commit_sha:
                try:
                    diff = get_commit_diff(exp.commit_sha, cwd=cwd)
                except Exception:
                    diff = "(diff unavailable)"

            parts = [
                f"Experiment: {exp.experiment_id}",
                f"Outcome: {exp.outcome}",
                f"Hypothesis: {exp.hypothesis}",
                f"Change: {exp.change_description}",
                f"Primary metric: {exp.primary_metric} {exp.primary_before} → {exp.primary_after}",
                f"Metrics before: {exp.metrics_before}",
                f"Metrics after: {exp.metrics_after}",
                f"Lesson: {exp.lesson}",
            ]
            if diff:
                parts.append(f"\nDiff:\n{diff[:3000]}")
            return "\n".join(parts)

    return f"Experiment {experiment_id} not found."


def get_metrics_trend(branch: str, repo_path: str) -> str:
    cwd = Path(repo_path)
    experiments = get_experiment_log(branch, cwd=cwd)

    if not experiments:
        return "No experiments yet."

    lines = []
    for exp in experiments:
        val = exp.primary_after if exp.primary_after is not None else "N/A"
        status = "+" if exp.outcome == "success" else "-"
        lines.append(f"{status} {exp.experiment_id}: {exp.primary_metric}={val}")
    return "\n".join(lines)


def get_best_experiment(branch: str, repo_path: str, policy_json: str) -> str:
    import json

    cwd = Path(repo_path)
    experiments = get_experiment_log(branch, cwd=cwd)
    policy = Policy.model_validate(json.loads(policy_json))
    best = derive_best_experiment(experiments, policy)
    if best is None:
        return "No qualifying experiment found."
    return (
        f"Best: {best.experiment_id}\n"
        f"Hypothesis: {best.hypothesis}\n"
        f"{best.primary_metric}: {best.primary_after}\n"
        f"Metrics: {best.metrics_after}"
    )


def _history_scripts(branch: str, repo_path: Path, policy: Policy) -> list[ScriptEntry]:
    policy_json = policy.model_dump_json()

    def _search(passed_only: bool = False, limit: int = 20) -> str:
        return search_experiments(branch, str(repo_path), passed_only, limit)

    def _details(experiment_id: str) -> str:
        return get_experiment_details(branch, str(repo_path), experiment_id)

    def _trend() -> str:
        return get_metrics_trend(branch, str(repo_path))

    def _best() -> str:
        return get_best_experiment(branch, str(repo_path), policy_json)

    return [
        ("search_experiments", "List experiments", _search),
        ("get_experiment_details", "Get experiment details", _details),
        ("get_metrics_trend", "Show metrics trend", _trend),
        ("get_best_experiment", "Find best experiment", _best),
    ]


def build_history_explorer(*, branch: str, repo_path: Path, policy: Policy) -> Skill:
    return build_skill(
        name="history-explorer",
        description=_DESCRIPTION,
        content=_CONTENT,
        scripts=_history_scripts(branch, repo_path, policy),
    )


def build_history_explorer_specs(
    *, branch: str, repo_path: Path, policy: Policy
) -> list[SkillSpec]:
    return build_skill_specs(
        name="history-explorer",
        scripts=_history_scripts(branch, repo_path, policy),
    )
