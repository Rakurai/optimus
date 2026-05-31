from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from typing import TYPE_CHECKING

from clo.agents.factory import create_agent

if TYPE_CHECKING:
    from agent_framework import Agent, ContextProvider, Skill


SYSTEM_PROMPT = files("clo.prompts").joinpath("proposer_critic.md").read_text()


def create_proposer_critic(
    deployment: str,
    skills: Sequence[Skill],
    context_providers: Sequence[ContextProvider] = (),
    addendum: str = "",
) -> Agent:
    """Create the adversarial proposer-critic agent.

    Run as the LLM portion of the proposer's Check stage. Reviews the
    candidate diff for rule violations the mechanical pre-check cannot see.
    The critic's structured output (``ValidatorReport``) is preserved
    through Slice 1; Slice 4 switches it to free prose.
    """
    return create_agent(
        name="proposer-critic",
        instructions=SYSTEM_PROMPT,
        deployment=deployment,
        skills=skills,
        context_providers=context_providers,
        addendum=addendum,
    )
