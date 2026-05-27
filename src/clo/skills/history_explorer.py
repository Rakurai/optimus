from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.experiment_history import derive_best_experiment
from clo.core.git_ops import get_commit_diff, get_experiment_log
from clo.models.policy import Policy

history_explorer = Skill(
    name="history-explorer",
    description=(
        "Search and inspect the experiment history stored as git commits. "
        "Use to find past experiments, review metrics trends, and avoid repeating failed approaches."
    ),
    content="""\
Explore the git-backed experiment history for this optimization run.

## Scripts

- `search_experiments` — List experiments matching criteria (passed/failed, metric range)
- `get_experiment_details` — Get full details of one experiment by ID
- `get_metrics_trend` — Show how the primary metric changed over experiments
- `get_best_experiment` — Find the best experiment according to policy criteria
""",
)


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
        metric_str = f"{exp.primary_metric}={exp.primary_after}" if exp.primary_after else "N/A"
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


# Register on the module-level skill for backward compatibility
history_explorer.script(name="search_experiments", description="List experiments")(
    search_experiments
)
history_explorer.script(name="get_experiment_details", description="Get experiment details")(
    get_experiment_details
)
history_explorer.script(name="get_metrics_trend", description="Show metrics trend")(
    get_metrics_trend
)
history_explorer.script(name="get_best_experiment", description="Find best experiment")(
    get_best_experiment
)


def build_history_explorer(*, branch: str, repo_path: Path, policy: Policy) -> Skill:
    skill = Skill(
        name="history-explorer",
        description=(
            "Search and inspect the experiment history stored as git commits. "
            "Use to find past experiments, review metrics trends, "
            "and avoid repeating failed approaches."
        ),
        content=history_explorer.content,
    )

    @skill.script(name="search_experiments", description="List experiments")
    def _search(passed_only: bool = False, limit: int = 20) -> str:
        return search_experiments(branch, str(repo_path), passed_only, limit)

    @skill.script(name="get_experiment_details", description="Get experiment details")
    def _details(experiment_id: str) -> str:
        return get_experiment_details(branch, str(repo_path), experiment_id)

    @skill.script(name="get_metrics_trend", description="Show metrics trend")
    def _trend() -> str:
        return get_metrics_trend(branch, str(repo_path))

    @skill.script(name="get_best_experiment", description="Find best experiment")
    def _best() -> str:
        return get_best_experiment(branch, str(repo_path), policy.model_dump_json())

    return skill
