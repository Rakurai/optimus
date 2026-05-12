from __future__ import annotations

from typing import TYPE_CHECKING

from clo.llm import get_openai_client

if TYPE_CHECKING:
    from agent_framework import Agent
from clo.skills.history_explorer import history_explorer
from clo.skills.memory_reader import memory_reader

SYSTEM_PROMPT = """You are an experiment planner for an optimization system. Given a failure analysis, experiment history, and the optimization surface, propose the next experiment hypothesis.

If you believe further experiments will not yield improvement, set stop_recommendation to true with a reason.

Respond with JSON matching this schema:
- hypothesis: what you expect the change to achieve
- target_surfaces: list of surface IDs to modify
- change_strategy: how to implement the change
- expected_impact: expected metric movement
- stop_recommendation: boolean
- stop_reason: null or reason to stop"""


def create_experiment_planner_agent(deployment: str = "gpt-4o") -> Agent:
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider(skills=[history_explorer, memory_reader])
    return client.as_agent(
        name="experiment-planner",
        instructions=SYSTEM_PROMPT,
        context_providers=[skills_provider],
    )
