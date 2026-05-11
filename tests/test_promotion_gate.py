from __future__ import annotations

import pytest

from clo.core.promotion_gate import (
    PromotionDecision,
    check_global_best,
    evaluate_promotion,
)
from clo.models.evaluation import EvaluationResult
from clo.models.policy import Policy


def _result(metrics: dict[str, float], passed: bool = True) -> EvaluationResult:
    return EvaluationResult(aggregate_metrics=metrics, passed=passed)


def _policy(
    mode: str = "constrained_objective",
    primary: str = "f1",
    direction: str = "maximize",
    min_improvement: float = 0.01,
    constraints: dict[str, float] | None = None,
    thresholds: dict[str, float] | None = None,
    weights: dict[str, float] | None = None,
) -> Policy:
    return Policy(
        objective={"primary_metric": primary, "direction": direction},
        promotion={
            "mode": mode,
            "min_improvement": min_improvement,
            "constraints": constraints or {},
            "thresholds": thresholds or {},
            "weights": weights or {},
        },
    )


class TestConstrainedObjective:
    def test_improvement_promotes(self) -> None:
        baseline = _result({"f1": 0.80})
        current = _result({"f1": 0.85})
        policy = _policy(min_improvement=0.01)
        decision = evaluate_promotion(current, baseline, policy)
        assert decision.promoted
        assert decision.metric_deltas["f1"] == pytest.approx(0.05)

    def test_insufficient_improvement_rejects(self) -> None:
        baseline = _result({"f1": 0.80})
        current = _result({"f1": 0.805})
        policy = _policy(min_improvement=0.01)
        decision = evaluate_promotion(current, baseline, policy)
        assert not decision.promoted

    def test_regression_rejects(self) -> None:
        baseline = _result({"f1": 0.80})
        current = _result({"f1": 0.75})
        policy = _policy(min_improvement=0.01)
        decision = evaluate_promotion(current, baseline, policy)
        assert not decision.promoted

    def test_constraint_violation_rejects(self) -> None:
        baseline = _result({"f1": 0.80, "cost": 0.05})
        current = _result({"f1": 0.90, "cost": 0.15})
        policy = _policy(constraints={"cost": 0.10})
        decision = evaluate_promotion(current, baseline, policy)
        assert not decision.promoted
        assert "constraint" in decision.reason.lower()

    def test_minimize_direction(self) -> None:
        baseline = _result({"latency": 500.0})
        current = _result({"latency": 400.0})
        policy = _policy(primary="latency", direction="minimize", min_improvement=10.0)
        decision = evaluate_promotion(current, baseline, policy)
        assert decision.promoted

    def test_missing_metric_rejects(self) -> None:
        baseline = _result({"f1": 0.80})
        current = _result({"accuracy": 0.90})
        policy = _policy()
        decision = evaluate_promotion(current, baseline, policy)
        assert not decision.promoted


class TestThreshold:
    def test_all_above_threshold(self) -> None:
        current = _result({"f1": 0.90, "precision": 0.85})
        policy = _policy(mode="threshold", thresholds={"f1": 0.80, "precision": 0.80})
        decision = evaluate_promotion(current, _result({}), policy)
        assert decision.promoted

    def test_below_threshold_rejects(self) -> None:
        current = _result({"f1": 0.70, "precision": 0.85})
        policy = _policy(mode="threshold", thresholds={"f1": 0.80, "precision": 0.80})
        decision = evaluate_promotion(current, _result({}), policy)
        assert not decision.promoted

    def test_missing_metric_rejects(self) -> None:
        current = _result({"f1": 0.90})
        policy = _policy(mode="threshold", thresholds={"f1": 0.80, "precision": 0.80})
        decision = evaluate_promotion(current, _result({}), policy)
        assert not decision.promoted


class TestWeightedScore:
    def test_weighted_improvement_promotes(self) -> None:
        baseline = _result({"f1": 0.80, "recall": 0.70})
        current = _result({"f1": 0.85, "recall": 0.75})
        policy = _policy(
            mode="weighted_score",
            weights={"f1": 0.7, "recall": 0.3},
            min_improvement=0.01,
        )
        decision = evaluate_promotion(current, baseline, policy)
        assert decision.promoted

    def test_weighted_regression_rejects(self) -> None:
        baseline = _result({"f1": 0.80, "recall": 0.70})
        current = _result({"f1": 0.79, "recall": 0.69})
        policy = _policy(
            mode="weighted_score",
            weights={"f1": 0.7, "recall": 0.3},
            min_improvement=0.01,
        )
        decision = evaluate_promotion(current, baseline, policy)
        assert not decision.promoted


class TestCheckGlobalBest:
    def test_new_best(self) -> None:
        global_best = _result({"f1": 0.80})
        current = _result({"f1": 0.85})
        policy = _policy()
        assert check_global_best(current, global_best, policy)

    def test_not_better(self) -> None:
        global_best = _result({"f1": 0.85})
        current = _result({"f1": 0.80})
        policy = _policy()
        assert not check_global_best(current, global_best, policy)

    def test_constraint_violation_not_best(self) -> None:
        global_best = _result({"f1": 0.80, "cost": 0.05})
        current = _result({"f1": 0.90, "cost": 0.15})
        policy = _policy(constraints={"cost": 0.10})
        assert not check_global_best(current, global_best, policy)
