from __future__ import annotations

from clo.llm import LLMCallResult, LLMConfig, call_llm
from clo.models.agents import FailureAnalysis
from clo.models.evaluation import EvaluationResult
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import Manifest
from clo.models.policy import Policy


SYSTEM_PROMPT = """You are a failure analyst for an optimization system. Given evaluation results, baseline metrics, and experiment history, identify root causes of failures and recommend next steps.

Respond with JSON matching this schema:
- root_causes: list of identified root causes
- failure_modes: list of specific failure patterns observed
- metric_analysis: summary of metric movement
- recommendations: list of actionable next steps"""


def analyze_failure(
    evaluation: EvaluationResult,
    baseline: EvaluationResult,
    history: list[ExperimentRecord],
    manifest: Manifest,
    policy: Policy,
    llm_config: LLMConfig,
) -> LLMCallResult[FailureAnalysis]:
    history_summary = "\n".join(
        f"- {r.experiment_id}: {r.hypothesis} → {r.decision.value}"
        for r in history[-10:]
    )

    user_content = f"""## Current Evaluation
Metrics: {evaluation.aggregate_metrics}
Passed: {evaluation.passed}
Failure modes: {evaluation.failure_modes or []}
Failure summary: {evaluation.failure_summary or 'None'}

## Baseline
Metrics: {baseline.aggregate_metrics}

## Objective
Primary metric: {policy.objective.primary_metric} (direction: {policy.objective.direction.value})

## Recent History
{history_summary or 'No prior experiments.'}

## Optimization Surface
{', '.join(s.id for s in manifest.surface)}"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]

    return call_llm(messages, FailureAnalysis, llm_config)


def mock_analyze_failure(
    evaluation: EvaluationResult,
    baseline: EvaluationResult,
    **kwargs: object,
) -> LLMCallResult[FailureAnalysis]:
    result = FailureAnalysis(
        root_causes=["Primary metric underperforming baseline"],
        failure_modes=["Low recall on structured data"],
        metric_analysis="Primary metric shows room for improvement.",
        recommendations=["Improve prompt specificity for table extraction"],
    )
    return LLMCallResult[FailureAnalysis](result=result)
