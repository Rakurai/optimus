from __future__ import annotations

from pydantic import BaseModel

from clo.models.evaluation import EvaluationResult
from clo.models.policy import Policy, PromotionConfig


class PromotionDecision(BaseModel):
    promoted: bool
    reason: str
    metric_deltas: dict[str, float]


def evaluate_promotion(
    current: EvaluationResult,
    baseline: EvaluationResult,
    policy: Policy,
) -> PromotionDecision:
    mode = policy.promotion.mode
    if mode == "constrained_objective":
        return _constrained_objective(current, baseline, policy)
    elif mode == "threshold":
        return _threshold(current, policy)
    elif mode == "weighted_score":
        return _weighted_score(current, baseline, policy)
    else:
        return PromotionDecision(
            promoted=False,
            reason=f"Unknown promotion mode: {mode}",
            metric_deltas={},
        )


def check_global_best(
    current: EvaluationResult,
    global_best: EvaluationResult,
    policy: Policy,
) -> bool:
    primary = policy.objective.primary_metric
    direction = policy.objective.direction

    current_val = current.aggregate_metrics.get(primary)
    best_val = global_best.aggregate_metrics.get(primary)

    if current_val is None or best_val is None:
        return False

    if not _constraints_satisfied(current, policy.promotion):
        return False

    if direction == "maximize":
        return current_val > best_val
    else:
        return current_val < best_val


def _constrained_objective(
    current: EvaluationResult,
    baseline: EvaluationResult,
    policy: Policy,
) -> PromotionDecision:
    primary = policy.objective.primary_metric
    direction = policy.objective.direction
    min_improvement = policy.promotion.min_improvement

    current_val = current.aggregate_metrics.get(primary)
    baseline_val = baseline.aggregate_metrics.get(primary)
    deltas = _compute_deltas(current, baseline)

    if current_val is None or baseline_val is None:
        return PromotionDecision(
            promoted=False,
            reason=f"Primary metric '{primary}' missing from results.",
            metric_deltas=deltas,
        )

    if not _constraints_satisfied(current, policy.promotion):
        return PromotionDecision(
            promoted=False,
            reason="Hard constraint violated.",
            metric_deltas=deltas,
        )

    if direction == "maximize":
        improvement = current_val - baseline_val
    else:
        improvement = baseline_val - current_val

    if improvement < min_improvement:
        return PromotionDecision(
            promoted=False,
            reason=f"Insufficient improvement: {improvement:.4f} < {min_improvement}",
            metric_deltas=deltas,
        )

    return PromotionDecision(
        promoted=True,
        reason=f"Primary metric improved by {improvement:.4f}.",
        metric_deltas=deltas,
    )


def _threshold(
    current: EvaluationResult,
    policy: Policy,
) -> PromotionDecision:
    thresholds = policy.promotion.thresholds or {}
    deltas: dict[str, float] = {}

    for metric, threshold in thresholds.items():
        val = current.aggregate_metrics.get(metric)
        if val is None:
            return PromotionDecision(
                promoted=False,
                reason=f"Metric '{metric}' missing from results.",
                metric_deltas=deltas,
            )
        deltas[metric] = val - threshold
        if val < threshold:
            return PromotionDecision(
                promoted=False,
                reason=f"Metric '{metric}' ({val:.4f}) below threshold ({threshold}).",
                metric_deltas=deltas,
            )

    return PromotionDecision(
        promoted=True,
        reason="All metrics meet thresholds.",
        metric_deltas=deltas,
    )


def _weighted_score(
    current: EvaluationResult,
    baseline: EvaluationResult,
    policy: Policy,
) -> PromotionDecision:
    weights = policy.promotion.weights or {}
    min_improvement = policy.promotion.min_improvement
    deltas = _compute_deltas(current, baseline)

    current_score = 0.0
    baseline_score = 0.0
    for metric, weight in weights.items():
        cur_val = current.aggregate_metrics.get(metric, 0.0)
        base_val = baseline.aggregate_metrics.get(metric, 0.0)
        current_score += cur_val * weight
        baseline_score += base_val * weight

    improvement = current_score - baseline_score

    if improvement < min_improvement:
        return PromotionDecision(
            promoted=False,
            reason=f"Weighted score improvement {improvement:.4f} < {min_improvement}.",
            metric_deltas=deltas,
        )

    return PromotionDecision(
        promoted=True,
        reason=f"Weighted score improved by {improvement:.4f}.",
        metric_deltas=deltas,
    )


def _constraints_satisfied(result: EvaluationResult, promotion: PromotionConfig) -> bool:
    constraints = promotion.constraints or {}
    for metric, limit in constraints.items():
        val = result.aggregate_metrics.get(metric)
        if val is not None and val > limit:
            return False
    return True


def _compute_deltas(
    current: EvaluationResult, baseline: EvaluationResult
) -> dict[str, float]:
    deltas: dict[str, float] = {}
    for key, val in current.aggregate_metrics.items():
        base_val = baseline.aggregate_metrics.get(key)
        if base_val is not None:
            deltas[key] = val - base_val
    return deltas
