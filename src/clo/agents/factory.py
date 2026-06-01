from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from typing import TYPE_CHECKING

from clo.adapters.base import AgentRole
from clo.llm import get_openai_client

if TYPE_CHECKING:
    from agent_framework import Agent, ContextProvider, Skill


# Each Role's prompt file lives at ``clo/prompts/<role>.md`` and the agent's
# display name is the role identifier with hyphens. Resolving from the role
# alone keeps the per-role wrapper modules from earning their keep — see #32.
_ROLE_PROMPT_FILES: dict[AgentRole, str] = {
    "patch_proposer": "patch_proposer.md",
    "experiment_planner": "experiment_planner.md",
    "success_evaluator": "success_evaluator.md",
    "failure_evaluator": "failure_evaluator.md",
    "memory_summarizer": "memory_summarizer.md",
}


def _load_prompt(filename: str) -> str:
    return files("clo.prompts").joinpath(filename).read_text()


def _build_agent(
    *,
    name: str,
    instructions: str,
    deployment: str,
    skills: Sequence[Skill],
    context_providers: Sequence[ContextProvider] = (),
    addendum: str = "",
) -> Agent:
    """Construct an ``agent_framework.Agent`` from a fully-resolved name and prompt.

    Lower-level seam used by :func:`create_agent` and by the adapter-internal
    proposer-critic agent (which is intentionally not a Role).
    """
    from agent_framework import SkillsProvider

    client = get_openai_client(deployment)
    skills_provider = SkillsProvider(skills=list(skills))
    full_instructions = instructions if not addendum else f"{instructions}\n\n{addendum}"
    return client.as_agent(
        name=name,
        instructions=full_instructions,
        context_providers=[skills_provider, *context_providers],
    )


def create_agent(
    role: AgentRole,
    deployment: str,
    skills: Sequence[Skill],
    context_providers: Sequence[ContextProvider] = (),
    addendum: str = "",
) -> Agent:
    """Single entry point for Role agent construction.

    Resolves the system prompt and display name from ``role`` so workflow
    executors do not pass a prompt filename through. ADR-0006 anticipates
    these wrappers folding into the future ``RoleRunner`` seam; collapsing
    them here shrinks that diff.
    """
    instructions = _load_prompt(_ROLE_PROMPT_FILES[role])
    name = role.replace("_", "-")
    return _build_agent(
        name=name,
        instructions=instructions,
        deployment=deployment,
        skills=skills,
        context_providers=context_providers,
        addendum=addendum,
    )
