from __future__ import annotations

from typing import Literal

from clo.core.goal_evaluator import GoalEvaluator, MetricTrajectoryEvaluator
from clo.models.experiment import CompletionReason, ExperimentRecord
from clo.models.policy import Policy


def _record(
    exp_id: str,
    outcome: Literal["success", "revise", "abandoned"],
    primary_after: float | None,
) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id=exp_id,
        outcome=outcome,
        hypothesis=f"Hypothesis for {exp_id}",
        change_description="test",
        primary_metric="f1",
        primary_before=0.5,
        primary_after=primary_after,
        metrics_after={"f1": primary_after} if primary_after is not None else {},
    )


def _policy(
    direction: str = "maximize",
    *,
    max_iterations: int = 20,
    max_abandoned_iterations: int | None = 5,
    no_improvement_after: int | None = None,
    target_score: float | None = None,
    improvement_epsilon: float | None = None,
) -> Policy:
    return Policy(
        objective={"primary_metric": "f1", "direction": direction},
        stop_conditions={
            "max_iterations": max_iterations,
            "max_abandoned_iterations": max_abandoned_iterations,
            "no_improvement_after": no_improvement_after,
            "target_score": target_score,
            "improvement_epsilon": improvement_epsilon,
        },
    )


def _best(history: list[ExperimentRecord], direction: str = "maximize") -> ExperimentRecord | None:
    successes = [r for r in history if r.outcome == "success" and r.primary_after is not None]
    if not successes:
        return None
    return max(
        successes,
        key=lambda r: r.primary_after if direction == "maximize" else -r.primary_after,  # type: ignore[operator,arg-type]
    )


class TestProtocol:
    def test_default_satisfies_protocol(self) -> None:
        evaluator: GoalEvaluator = MetricTrajectoryEvaluator()
        assert isinstance(evaluator, GoalEvaluator)


class TestBudgetExhausted:
    def test_max_iterations(self) -> None:
        history = [_record(f"exp-{i:03d}", "success", 0.5 + 0.01 * i) for i in range(3)]
        policy = _policy(max_iterations=3)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is CompletionReason.budget_exhausted

    def test_under_max_iterations_keeps_going(self) -> None:
        history = [_record(f"exp-{i:03d}", "success", 0.5 + 0.01 * i) for i in range(2)]
        policy = _policy(max_iterations=3)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is None

    def test_max_abandoned_iterations(self) -> None:
        history = [_record(f"exp-{i:03d}", "abandoned", None) for i in range(2)]
        policy = _policy(max_iterations=20, max_abandoned_iterations=2)
        reason = MetricTrajectoryEvaluator().check(history, policy, None)
        assert reason is CompletionReason.budget_exhausted

    def test_budget_wins_over_plateau(self) -> None:
        # Both max_iterations and the stall plateau fire simultaneously; the
        # evaluator reports budget_exhausted (checked first).
        history = [_record(f"exp-{i:03d}", "success", 0.5) for i in range(3)]
        policy = _policy(max_iterations=3, no_improvement_after=2)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is CompletionReason.budget_exhausted


class TestConvergedTargetScore:
    def test_target_reached_maximize(self) -> None:
        history = [_record("exp-001", "success", 0.91)]
        policy = _policy(max_iterations=20, target_score=0.9)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is CompletionReason.converged

    def test_target_exact_hit_counts(self) -> None:
        history = [_record("exp-001", "success", 0.9)]
        policy = _policy(max_iterations=20, target_score=0.9)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is CompletionReason.converged

    def test_target_not_reached(self) -> None:
        history = [_record("exp-001", "success", 0.85)]
        policy = _policy(max_iterations=20, target_score=0.9)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is None

    def test_target_reached_minimize(self) -> None:
        history = [_record("exp-001", "success", 100.0)]
        policy = _policy("minimize", max_iterations=20, target_score=120.0)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history, "minimize"))
        assert reason is CompletionReason.converged


class TestConvergedStall:
    def test_no_improvement_after_triggers(self) -> None:
        # First improves, then two flat iterations → stall count 2.
        history = [
            _record("exp-001", "success", 0.80),
            _record("exp-002", "success", 0.80),
            _record("exp-003", "success", 0.80),
        ]
        policy = _policy(max_iterations=20, no_improvement_after=2)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is CompletionReason.converged

    def test_steady_improvement_keeps_going(self) -> None:
        history = [_record(f"exp-{i:03d}", "success", 0.80 + 0.05 * i) for i in range(4)]
        policy = _policy(max_iterations=20, no_improvement_after=2)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is None


class TestImprovementEpsilon:
    def test_sub_epsilon_crawl_counts_as_stall(self) -> None:
        # Each step improves, but by less than epsilon → reads as a plateau.
        history = [
            _record("exp-001", "success", 0.800),
            _record("exp-002", "success", 0.801),
            _record("exp-003", "success", 0.802),
        ]
        policy = _policy(max_iterations=20, no_improvement_after=2, improvement_epsilon=0.05)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is CompletionReason.converged

    def test_above_epsilon_resets_stall(self) -> None:
        history = [
            _record("exp-001", "success", 0.80),
            _record("exp-002", "success", 0.90),
            _record("exp-003", "success", 1.00),
        ]
        policy = _policy(max_iterations=20, no_improvement_after=2, improvement_epsilon=0.05)
        reason = MetricTrajectoryEvaluator().check(history, policy, _best(history))
        assert reason is None


class TestStandaloneInvariant:
    def test_no_external_state_required(self) -> None:
        # The evaluator judges termination purely from history + policy +
        # best; it never reaches for a KG or any meta-layer component.
        history = [_record("exp-001", "success", 0.80)]
        policy = _policy(max_iterations=20)
        # A bare call with only the three documented arguments must work.
        assert MetricTrajectoryEvaluator().check(history, policy, _best(history)) is None
