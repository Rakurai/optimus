"""The stop conditions, judged from committed history (pure)."""

from __future__ import annotations

import pytest

from clo.core.stop_check import check_stop
from clo.models.experiment import CompletionReason, ExperimentRecord
from clo.models.policy import Policy


def _policy(direction: str = "maximize", **stop: object) -> Policy:
    return Policy.model_validate(
        {
            "objective": {"primary_metric": "f1", "direction": direction},
            "stop_conditions": {"max_iterations": 0, "max_abandoned_iterations": 0, **stop},
        }
    )


def _success(score: float) -> ExperimentRecord:
    return ExperimentRecord(run_id="r", experiment_id="e", primary_after=score)


def _abandoned() -> ExperimentRecord:
    return ExperimentRecord(run_id="r", experiment_id="e", outcome="abandoned")


def _check(history: list[ExperimentRecord], policy: Policy) -> CompletionReason | None:
    from clo.core.experiment_history import derive_best_experiment

    return check_stop(history, policy, derive_best_experiment(history, policy))


def test_no_stop_condition_met_keeps_going() -> None:
    assert _check([_success(0.5)], _policy(max_iterations=5)) is None


def test_max_iterations_counts_committed_experiments_not_abandoned_ones() -> None:
    policy = _policy(max_iterations=2)

    assert _check([_success(0.5), _abandoned()], policy) is None
    assert _check([_success(0.5), _success(0.6)], policy) is CompletionReason.budget_exhausted


def test_max_abandoned_iterations_stops_the_run() -> None:
    policy = _policy(max_abandoned_iterations=2)

    assert _check([_abandoned()], policy) is None
    assert _check([_abandoned(), _abandoned()], policy) is CompletionReason.budget_exhausted


@pytest.mark.parametrize(
    ("direction", "scores", "reached"),
    [
        ("maximize", [0.8], True),
        ("maximize", [0.79], False),
        ("minimize", [0.8], True),
        ("minimize", [0.81], False),
    ],
)
def test_target_score_is_direction_aware_and_an_exact_hit_counts(
    direction: str, scores: list[float], reached: bool
) -> None:
    result = _check([_success(s) for s in scores], _policy(direction, target_score=0.8))

    assert (result is CompletionReason.converged) is reached


def test_no_improvement_after_counts_consecutive_stalls() -> None:
    policy = _policy(no_improvement_after=2)

    assert _check([_success(0.5), _success(0.5)], policy) is None
    assert _check([_success(0.5), _success(0.5), _success(0.4)], policy) is CompletionReason.converged


def test_improvement_epsilon_makes_a_crawl_a_plateau() -> None:
    policy = _policy(no_improvement_after=2, improvement_epsilon=0.1)

    assert _check([_success(0.5), _success(0.52), _success(0.53)], policy) is CompletionReason.converged
