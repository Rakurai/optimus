from __future__ import annotations

from clo.llm import get_openai_client
from clo.models.agents import FailureAnalysis
from clo.models.evaluation import EvaluationResult
from clo.skills.history_explorer import history_explorer
from clo.skills.memory_reader import memory_reader


SYSTEM_PROMPT = """You are a failure analyst for an optimization system. Given evaluation results, baseline metrics, and experiment history, identify root causes of failures and recommend next steps.

Respond with JSON matching this schema:
- root_causes: list of identified root causes
- failure_modes: list of specific failure patterns observed
- metric_analysis: summary of metric movement
- recommendations: list of actionable next steps"""


def create_failure_analyst_agent(deployment: str = "gpt-4o"):
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider([history_explorer, memory_reader])
    return client.as_agent(
        name="failure-analyst",
        instructions=SYSTEM_PROMPT,
        context_providers=[skills_provider],
    )


def mock_analyze_failure(
    evaluation: EvaluationResult,
    baseline: EvaluationResult,
    **kwargs: object,
) -> FailureAnalysis:
    return FailureAnalysis(
        root_causes=["Primary metric underperforming baseline"],
        failure_modes=["Low recall on structured data"],
        metric_analysis="Primary metric shows room for improvement.",
        recommendations=["Improve prompt specificity for table extraction"],
    )
