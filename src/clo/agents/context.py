from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_framework import ContextProvider

if TYPE_CHECKING:
    from agent_framework import AgentSession, SessionContext, SupportsAgentRun


class IterationContextProvider(ContextProvider):
    """Injects per-iteration dynamic context into the agent session."""

    def __init__(self, instructions: str) -> None:
        super().__init__(source_id="iteration-context")
        self._instructions = instructions

    async def before_run(
        self,
        *,
        agent: SupportsAgentRun,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        if context.instructions is None:
            context.instructions = []
        context.instructions.append(self._instructions)


class RepairContextProvider(ContextProvider):
    """Injects original plan + repair direction + prior failed repair attempts."""

    def __init__(
        self,
        original_plan: str,
        repair_direction: str,
        prior_repair_attempts: list[str],
    ) -> None:
        super().__init__(source_id="repair-context")
        self._original_plan = original_plan
        self._repair_direction = repair_direction
        self._prior_repair_attempts = prior_repair_attempts

    async def before_run(
        self,
        *,
        agent: SupportsAgentRun,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        if context.instructions is None:
            context.instructions = []
        attempts_text = (
            "\n".join(f"  - {a}" for a in self._prior_repair_attempts)
            if self._prior_repair_attempts
            else "  (none)"
        )
        context.instructions.append(
            f"REPAIR MODE — do not change the plan, fix the implementation.\n\n"
            f"Original plan:\n{self._original_plan}\n\n"
            f"Repair direction:\n{self._repair_direction}\n\n"
            f"Prior failed repair attempts:\n{attempts_text}"
        )


class CompositeContextProvider(ContextProvider):
    """Fans out before_run to a list of child providers in order."""

    def __init__(self, providers: list[ContextProvider]) -> None:
        super().__init__(source_id="composite-context")
        self._providers = providers

    async def before_run(
        self,
        *,
        agent: SupportsAgentRun,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        for provider in self._providers:
            await provider.before_run(agent=agent, session=session, context=context, state=state)
