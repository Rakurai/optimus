"""Pluggable termination judgment for the optimization loop (issue #54).

The run loop asks a :class:`GoalEvaluator` each iteration whether the run is
done and, if so, *why* — a typed :class:`CompletionReason`. v1 ships exactly
one implementation, :class:`MetricTrajectoryEvaluator`, which subsumes the
former hardcoded ``_check_stop_conditions`` plus ``target_score`` activation
and the ``improvement_epsilon`` plateau rule.

The seam (PRD #50 D1/D3) exists so the future meta-layer can drop in
discover/verify terminal semantics without touching the run loop. The
standalone invariant (D3): the evaluator MUST judge termination from signals
it computes itself — it never requires a Knowledge Graph or any meta-layer
component.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from clo.core.experiment_history import _is_better, derive_stall_count
from clo.models.experiment import CompletionReason, ExperimentRecord
from clo.models.policy import Policy


@runtime_checkable
class GoalEvaluator(Protocol):
    """Decides whether a run has reached a terminal state (PRD #50 D1).

    ``check`` is called at the top of each iteration, before the next
    candidate is proposed. It returns the :class:`CompletionReason` that
    ended the run, or ``None`` to keep going. Implementations derive their
    verdict from the committed ``history``, the ``policy``, and the current
    ``best_experiment`` — never from external state.
    """

    def check(
        self,
        history: list[ExperimentRecord],
        policy: Policy,
        best_experiment: ExperimentRecord | None,
    ) -> CompletionReason | None: ...


class MetricTrajectoryEvaluator:
    """The v1 default: terminate on budget, plateau, or target (issue #54).

    Judges termination purely from metric movement on the committed history:

    * ``max_iterations`` / ``max_abandoned_iterations`` budgets exhausted →
      :attr:`CompletionReason.budget_exhausted`.
    * ``target_score`` reached by the current best (direction-aware) →
      :attr:`CompletionReason.converged`. This activates the formerly dead
      ``target_score`` field.
    * ``no_improvement_after`` consecutive non-improving iterations (where
      "improving" honors ``improvement_epsilon``) → :attr:`converged`.

    Order matters: budgets are checked first so a run that simultaneously
    hits ``max_iterations`` and a plateau reports ``budget_exhausted`` (the
    operator-facing reason for "I ran out of room"), and ``target_score`` is
    checked before the plateau so a converged-on-target run is never
    mislabeled as a stall.
    """

    def check(
        self,
        history: list[ExperimentRecord],
        policy: Policy,
        best_experiment: ExperimentRecord | None,
    ) -> CompletionReason | None:
        sc = policy.stop_conditions

        experiment_count = sum(1 for r in history if r.outcome != "abandoned")
        abandoned_count = sum(1 for r in history if r.outcome == "abandoned")

        if sc.max_iterations and experiment_count >= sc.max_iterations:
            return CompletionReason.budget_exhausted

        if sc.max_abandoned_iterations and abandoned_count >= sc.max_abandoned_iterations:
            return CompletionReason.budget_exhausted

        if target_reached(policy, best_experiment):
            return CompletionReason.converged

        if sc.no_improvement_after:
            stall = derive_stall_count(history, policy)
            if stall >= sc.no_improvement_after:
                return CompletionReason.converged

        return None


def target_reached(policy: Policy, best_experiment: ExperimentRecord | None) -> bool:
    """True when ``best_experiment`` has met ``policy``'s ``target_score``.

    The single predicate behind both the :class:`MetricTrajectoryEvaluator`
    ``converged`` verdict and the ``stop_reason`` text the run loop renders
    for it — keeping the two in one place so the verdict and its description
    can never disagree on whether the target was the cause.
    """
    sc = policy.stop_conditions
    return (
        sc.target_score is not None
        and best_experiment is not None
        and best_experiment.primary_after is not None
        and reached_target(
            best_experiment.primary_after,
            sc.target_score,
            policy.objective.direction.value,
        )
    )


def reached_target(value: float, target: float, direction: str) -> bool:
    """True once ``value`` meets-or-beats ``target`` in ``direction``.

    Reuses :func:`_is_better` for the strict comparison and treats an exact
    hit as reaching the target.
    """
    return value == target or _is_better(value, target, direction)
