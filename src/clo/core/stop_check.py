"""The run's stop conditions, judged from the committed history."""

from __future__ import annotations

from clo.core.experiment_history import _is_better, derive_stall_count
from clo.models.experiment import CompletionReason, ExperimentRecord
from clo.models.policy import Policy


def check_stop(
    history: list[ExperimentRecord],
    policy: Policy,
    best_experiment: ExperimentRecord | None,
) -> CompletionReason | None:
    """The reason the run is done, or ``None`` to keep going.

    Budgets are checked first, so a run that hits ``max_iterations`` and a plateau together reports
    ``budget_exhausted``. ``target_score`` is checked before the plateau so a run that converged on
    the target is never reported as a stall.
    """
    sc = policy.stop_conditions

    experiment_count = sum(1 for r in history if r.outcome != "abandoned")
    abandoned_count = sum(1 for r in history if r.outcome == "abandoned")

    if sc.max_iterations and experiment_count >= sc.max_iterations:
        return CompletionReason.budget_exhausted

    if sc.max_abandoned_iterations and abandoned_count >= sc.max_abandoned_iterations:
        return CompletionReason.budget_exhausted

    if target_reached(policy, best_experiment):
        return CompletionReason.converged

    if sc.no_improvement_after and derive_stall_count(history, policy) >= sc.no_improvement_after:
        return CompletionReason.converged

    return None


def target_reached(policy: Policy, best_experiment: ExperimentRecord | None) -> bool:
    """True when ``best_experiment`` is feasible and meets ``policy``'s ``target_score``."""
    target = policy.stop_conditions.target_score
    if (
        target is None
        or best_experiment is None
        or not best_experiment.feasible
        or best_experiment.primary_after is None
    ):
        return False
    value = best_experiment.primary_after
    return value == target or _is_better(value, target, policy.objective.direction.value)
