from __future__ import annotations

from collections.abc import Sequence
from importlib.resources import files
from typing import TYPE_CHECKING

from clo.adapters.base import AgentRole
from clo.llm import Endpoint, get_openai_client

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
    endpoint: Endpoint | None = None,
) -> Agent:
    """Construct an ``agent_framework.Agent`` from a fully-resolved name and prompt.

    Lower-level seam used by :func:`create_agent` and by the adapter-internal
    proposer-critic agent (which is intentionally not a Role).
    """
    from agent_framework import SkillsProvider

    client = (
        get_openai_client(deployment)
        if endpoint is None
        else get_openai_client(deployment, endpoint)
    )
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
    endpoint: Endpoint | None = None,
) -> Agent:
    """Non-Role agent factory — used only by ``proposer_critic``.

    Workflow Roles flow through :class:`~clo.role_runner.RoleRunner` as of
    ADR-0006 (#38) and do not call this. The proposer's adversarial critic
    is intentionally not a Role (ADR-0006); it constructs its agent
    directly through this seam so its retry / schema policy stays
    independent of the runner-mediated Roles.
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
        endpoint=endpoint,
    )


def load_role_instructions(role: AgentRole) -> str:
    """Return a Role's base system prompt (no adapter addendum applied).

    Workflow executors merge this with ``adapter.prompt_fragment(role)``
    before crossing the runner seam (ADR-0006).
    """
    return _load_prompt(_ROLE_PROMPT_FILES[role])
