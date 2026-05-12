from __future__ import annotations

from typing import TYPE_CHECKING

from clo.llm import get_openai_client

if TYPE_CHECKING:
    from agent_framework import Agent
from clo.skills.history_explorer import history_explorer
from clo.skills.memory_reader import memory_reader

SYSTEM_PROMPT = """You are a failure analyst for an optimization system. Given evaluation results, baseline metrics, and experiment history, identify root causes of failures and recommend next steps.

Respond with JSON matching this schema:
- root_causes: list of identified root causes
- failure_modes: list of specific failure patterns observed
- metric_analysis: summary of metric movement
- recommendations: list of actionable next steps"""


def create_failure_analyst_agent(deployment: str = "gpt-4o") -> Agent:
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider(skills=[history_explorer, memory_reader])
    return client.as_agent(
        name="failure-analyst",
        instructions=SYSTEM_PROMPT,
        context_providers=[skills_provider],
    )
