from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from typing import TYPE_CHECKING

from clo.agents.factory import _build_agent

if TYPE_CHECKING:
    from agent_framework import Agent, ContextProvider, Skill

    from clo.llm import Endpoint


SYSTEM_PROMPT = files("clo.prompts").joinpath("proposer_critic.md").read_text()


def create_proposer_critic(
    deployment: str,
    skills: Sequence[Skill],
    context_providers: Sequence[ContextProvider] = (),
    addendum: str = "",
    endpoint: Endpoint | None = None,
) -> Agent:
    """Create the adversarial proposer-critic agent.

    Invoked as the LLM portion of the proposer Role's Check stage (PRD #16).
    Reviews the candidate diff for rule violations the mechanical pre-check
    cannot see. Output is **free prose** (PRD #16 Slice 4) — advisory,
    delivered verbatim as the proposer's next-attempt Feedback.

    Intentionally not a workflow Role (per ADR-0006), so it bypasses the
    Role-keyed :func:`create_agent` and constructs through the lower-level
    ``_build_agent`` seam.
    """
    return _build_agent(
        name="proposer-critic",
        instructions=SYSTEM_PROMPT,
        deployment=deployment,
        skills=skills,
        context_providers=context_providers,
        addendum=addendum,
        endpoint=endpoint,
    )
