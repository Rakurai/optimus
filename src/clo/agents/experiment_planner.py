from __future__ import annotations

from clo.llm import LLMCallResult, LLMConfig, call_llm
from clo.models.agents import ExperimentPlan, FailureAnalysis
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import Manifest
from clo.models.policy import Policy


SYSTEM_PROMPT = """You are an experiment planner for an optimization system. Given a failure analysis, experiment history, and the optimization surface, propose the next experiment hypothesis.

If you believe further experiments will not yield improvement, set stop_recommendation to true with a reason.

Respond with JSON matching this schema:
- hypothesis: what you expect the change to achieve
- target_surfaces: list of surface IDs to modify
- change_strategy: how to implement the change
- expected_impact: expected metric movement
- stop_recommendation: boolean
- stop_reason: null or reason to stop"""


def plan_experiment(
    failure_analysis: FailureAnalysis,
    history: list[ExperimentRecord],
    manifest: Manifest,
    policy: Policy,
    lessons: str,
    failed_directions: str,
    llm_config: LLMConfig,
) -> LLMCallResult[ExperimentPlan]:
    history_summary = "\n".join(
        f"- {r.experiment_id}: {r.hypothesis} → {r.decision.value} (primary: {r.primary_before} → {r.primary_after})"
        for r in history[-10:]
    )

    surface_desc = "\n".join(
        f"- {s.id} ({s.kind}): {s.description}" for s in manifest.surface
    )

    user_content = f"""## Failure Analysis
Root causes: {failure_analysis.root_causes}
Failure modes: {failure_analysis.failure_modes}
Recommendations: {failure_analysis.recommendations}

## Objective
Primary metric: {policy.objective.primary_metric} (direction: {policy.objective.direction.value})

## Optimization Surface
{surface_desc}

## Experiment History
{history_summary or 'No prior experiments.'}

## Lessons Learned
{lessons or 'None yet.'}

## Failed Directions
{failed_directions or 'None yet.'}"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]

    return call_llm(messages, ExperimentPlan, llm_config)


def mock_plan_experiment(**kwargs: object) -> LLMCallResult[ExperimentPlan]:
    result = ExperimentPlan(
        hypothesis="Improve prompt with explicit table structure instructions",
        target_surfaces=["prompt.main"],
        change_strategy="Add row/column preservation directives to the main prompt",
        expected_impact="field_f1 +0.03",
    )
    return LLMCallResult[ExperimentPlan](result=result)
