from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from typing import TYPE_CHECKING

from clo.agents.factory import create_agent

if TYPE_CHECKING:
    from agent_framework import Agent, ContextProvider, Skill

SYSTEM_PROMPT = files("clo.prompts").joinpath("failure_analyst.md").read_text()


def create_failure_analyst_agent(
    deployment: str,
    skills: Sequence[Skill],
    context_providers: Sequence[ContextProvider] = (),
) -> Agent:
    return create_agent(
        name="failure-analyst",
        instructions=SYSTEM_PROMPT,
        deployment=deployment,
        skills=skills,
        context_providers=context_providers,
    )
