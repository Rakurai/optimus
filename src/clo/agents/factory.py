from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from clo.llm import get_openai_client

if TYPE_CHECKING:
    from agent_framework import Agent, ContextProvider, Skill


def create_agent(
    *,
    name: str,
    instructions: str,
    deployment: str,
    skills: Sequence[Skill],
    context_providers: Sequence[ContextProvider] = (),
    addendum: str = "",
) -> Agent:
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider(skills=list(skills))
    full_instructions = instructions if not addendum else f"{instructions}\n\n{addendum}"
    return client.as_agent(
        name=name,
        instructions=full_instructions,
        context_providers=[skills_provider, *context_providers],
    )
