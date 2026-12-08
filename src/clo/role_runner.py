"""Role-execution seam (ADR-0006).

The :class:`RoleRunner` Protocol decouples "how a Role talks to its underlying
LLM" from "what the framework asks of a Role." Today's in-process behavior
ships as :class:`DefaultRoleRunner`; future runners (Claude CLI harness,
Ollama, …) live alongside without rippling into the workflow graph.

Boundary contract (see ADR-0006):

* **Two strings cross the seam.** ``instructions`` (system/base prompt +
  adapter addendum, pre-merged) and ``dynamic_prompt`` (per-iteration
  content + trigger + any retry Feedback). The framework resolves all
  context providers to text before calling the runner.
* **Skills cross as :class:`SkillSpec`.** One spec per script — a multi-script
  ``agent_framework.Skill`` is reconstituted inside :class:`DefaultRoleRunner`.
* **Schema retry is the runner's job.** :class:`DefaultRoleRunner` runs its
  own bounded loop against ``policy.stop_conditions.schema_retry_cap`` and
  raises :class:`clo.llm.StructuredOutputError` on exhaustion. The framework
  loop in :mod:`clo.core.role_loop` owns *Check* retry only.
* **Transient infrastructure failures bubble out.** :class:`TransientCallError`
  is unchanged across the seam; the chain halts at run-loop level.

The mock boundary for tests is :func:`get_openai_client` re-exported here —
patch ``clo.role_runner.get_openai_client``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, ClassVar, Protocol, Self, runtime_checkable

from pydantic import BaseModel, model_validator

from clo.llm import Endpoint, StructuredOutputError, classified_run, get_openai_client

if TYPE_CHECKING:
    from agent_framework import Agent

    from clo.messages import IterationContext

__all__ = [
    "DefaultRoleRunner",
    "Endpoint",
    "RoleRunner",
    "SkillSpec",
    "get_openai_client",
    "reconcile_skills",
    "typed_call",
]


class SkillSpec(BaseModel):
    """Framework-owned skill spec that crosses the runner seam.

    A spec is exactly one of two shapes:

    * **Shape 1 (optimus-executed):** ``invoke`` is set; the runner exposes
      this callable to the harnessed model and bridges its tool-call traffic
      back into optimus's process.
    * **Shape 2 (harness-executed):** ``harness_alias`` is set (e.g.
      ``"claude-code:Read"``); the harness runs the tool itself and the
      runner only forwards a name.

    The two shapes are mutually exclusive — a ``model_validator`` rejects
    malformed combinations at construction time.
    """

    name: str
    description: str
    input_schema: dict[str, Any] | None = None
    invoke: Callable[..., Any] | None = None
    harness_alias: str | None = None

    model_config = {"arbitrary_types_allowed": True}

    @model_validator(mode="after")
    def _exactly_one_shape(self) -> Self:
        has_invoke = self.invoke is not None
        has_alias = self.harness_alias is not None
        if has_invoke == has_alias:
            raise ValueError(
                "SkillSpec must set exactly one of `invoke` (Shape 1) or `harness_alias` (Shape 2)."
            )
        return self


@runtime_checkable
class RoleRunner(Protocol):
    """Run a Role's LLM call, hiding the underlying runtime.

    The framework does not care whether the runner builds an
    ``agent_framework.Agent``, shells out to ``claude -p``, or proxies to
    Ollama — it hands two strings, a typed response shape, and the
    iteration context, and gets a parsed value back.
    """

    supported_harness_aliases: ClassVar[set[str]]
    """Shape-2 ``harness_alias`` strings this runner can execute.

    Used at chain start by :func:`reconcile_skills` — Shape-2 specs whose
    alias is not in this set are dropped with a warning. The default
    in-process runner declares the empty set.
    """

    async def run_role[T: BaseModel](
        self,
        instructions: str,
        dynamic_prompt: str,
        skills: Sequence[SkillSpec],
        response_format: type[T],
        ctx: IterationContext,
    ) -> T:
        """Run the Role and return its parsed structured output.

        Raises:
            StructuredOutputError: schema-retry budget exhausted.
            TransientCallError: transient infrastructure burnout (caller
                halts the chain — does not consume an abandoned slot).
        """
        ...


class DefaultRoleRunner:
    """In-process runner backed by ``agent_framework.Agent``.

    Owns its own bounded schema-retry loop (using
    ``policy.stop_conditions.schema_retry_cap``) and surfaces
    :class:`StructuredOutputError` only on exhaustion. The framework
    loop in :mod:`clo.core.role_loop` then translates that into a
    one-shot :class:`~clo.core.role_loop.RoleSchemaBurnout` terminal.

    The optional ``agent_name`` is propagated to the constructed
    ``agent_framework.Agent`` so observability tooling (and ADR-0003
    test mocks that dispatch on ``as_agent(name=…)``) can route per-Role.
    """

    supported_harness_aliases: ClassVar[set[str]] = set()

    def __init__(self, *, agent_name: str = "role-runner") -> None:
        self._agent_name = agent_name

    async def run_role[T: BaseModel](
        self,
        instructions: str,
        dynamic_prompt: str,
        skills: Sequence[SkillSpec],
        response_format: type[T],
        ctx: IterationContext,
    ) -> T:
        from clo.messages import IterationContext as _IterationContext

        # ``ctx`` is typed against the Protocol; downcast to read policy
        # without forcing every runner to import IterationContext.
        assert isinstance(ctx, _IterationContext)
        return await typed_call(
            instructions=instructions,
            prompt=dynamic_prompt,
            response_format=response_format,
            deployment=ctx.policy.optimizer.deployment,
            schema_retry_cap=ctx.policy.stop_conditions.schema_retry_cap,
            transient_retry_cap=ctx.policy.stop_conditions.transient_retry_cap,
            skills=skills,
            agent_name=self._agent_name,
        )


async def typed_call[T: BaseModel](
    *,
    instructions: str,
    prompt: str,
    response_format: type[T],
    deployment: str,
    schema_retry_cap: int,
    transient_retry_cap: int,
    skills: Sequence[SkillSpec] = (),
    agent_name: str = "typed-call",
    endpoint: Endpoint | None = None,
) -> T:
    """Run a structured-output LLM call with schema retry and transient classification.

    The framework's call machinery without chain-level semantics. Adapters use
    this for internal LLM calls (e.g. a deterministic plugin evaluator that
    runs a VLM contact-sheet analyzer) that need the same retry/exception
    patterns as Roles but are *not* Roles — there is no `RoleSpec`,
    `AbandonSignal`, or `<role>_malformed` abandon reason involved.

    On schema-retry exhaustion this raises :class:`StructuredOutputError`; on
    transient-retry exhaustion it raises :class:`TransientCallError`. The
    caller decides what those mean in its own context (surface as evaluator
    error, map onto a runner-output field, etc.) — the framework holds no
    opinion.

    :class:`DefaultRoleRunner` is a thin wrapper over this primitive that
    pulls the caps and deployment from :class:`IterationContext`; chain-level
    abandon semantics live one layer up in :func:`clo.core.role_spec.drive_role`.

    ``endpoint`` addresses an explicit OpenAI-compatible endpoint for this
    call, overriding the environment-selected one; ``deployment`` is then the
    model name that endpoint serves.

    Telemetry / cost / wire-level trust hooks attach to
    :func:`clo.llm.classified_run` (the single LLM call site), so additions
    there flow through ``typed_call`` automatically.
    """
    framework_skill = _specs_to_framework_skill(skills)

    feedback = ""
    attempts = 0
    while True:
        full_prompt = prompt if not feedback else f"{prompt}\n\n{feedback}"
        agent = _build_framework_agent(
            name=agent_name,
            instructions=instructions,
            deployment=deployment,
            framework_skill=framework_skill,
            endpoint=endpoint,
        )
        try:
            _response, value = await classified_run(
                agent,
                full_prompt,
                response_format=response_format,
                transient_retry_cap=transient_retry_cap,
            )
            return value
        except StructuredOutputError as exc:
            attempts += 1
            if attempts > schema_retry_cap:
                raise
            feedback = exc.to_feedback(response_format.__name__)
            continue


def _specs_to_framework_skill(specs: Sequence[SkillSpec]) -> Any:  # noqa: ANN401 -- ``agent_framework.Skill``
    """Reconstitute a multi-script ``agent_framework.Skill`` from spec list.

    Specs are grouped by the prefix before the first ``"."`` in their name —
    e.g. ``"history-explorer.search_experiments"`` lands under the
    ``history-explorer`` skill. Shape-2 (harness_alias) specs are silently
    skipped here; they are reconciled out of scope for the default runner
    by :func:`reconcile_skills` before this is called.
    """
    from agent_framework import Skill

    grouped: dict[str, list[SkillSpec]] = {}
    for spec in specs:
        if spec.invoke is None:
            continue
        prefix, _, _ = spec.name.partition(".")
        grouped.setdefault(prefix, []).append(spec)

    if not grouped:
        # Empty skill — agent_framework needs *something* registered.
        return Skill(name="empty", description="(no skills)", content="")

    # Pick a synthesized container skill — name does not need to match
    # anything externally observable in tests.
    if len(grouped) == 1:
        prefix, items = next(iter(grouped.items()))
        skill = Skill(name=prefix, description=f"{prefix} skill", content="")
        for spec in items:
            _, _, script_name = spec.name.partition(".")
            skill.script(name=script_name or spec.name, description=spec.description)(spec.invoke)
        return skill

    # Multiple groups — collapse into one container; script names keep their
    # full ``prefix.script`` form so callers don't see name collisions.
    skill = Skill(name="combined", description="combined skills", content="")
    for items in grouped.values():
        for spec in items:
            skill.script(name=spec.name, description=spec.description)(spec.invoke)
    return skill


def _build_framework_agent(
    *,
    name: str,
    instructions: str,
    deployment: str,
    framework_skill: Any,  # noqa: ANN401 -- ``agent_framework.Skill``
    endpoint: Endpoint | None = None,
) -> Agent:
    """Build an ``agent_framework.Agent`` with the framework skill registered."""
    from agent_framework import SkillsProvider

    # Only pass ``endpoint`` when set so one-argument test doubles keep working.
    client = (
        get_openai_client(deployment)
        if endpoint is None
        else get_openai_client(deployment, endpoint)
    )
    skills_provider = SkillsProvider(skills=[framework_skill])
    return client.as_agent(
        name=name,
        instructions=instructions,
        context_providers=[skills_provider],
    )


def reconcile_skills(
    specs: Sequence[SkillSpec],
    runner: RoleRunner,
    *,
    role: str,
    on_drop: Callable[[str, list[SkillSpec]], None] | None = None,
) -> list[SkillSpec]:
    """Drop Shape-2 specs whose alias the runner cannot execute.

    Shape-1 (``invoke``-only) specs always cross — the runner can decide
    whether to register them. Shape-2 (``harness_alias``-only) specs are
    dropped if their alias is not in ``runner.supported_harness_aliases``.

    ``on_drop(role, dropped)`` is invoked when at least one spec is
    dropped — callers wire it to ``ProgressEmitter.emit`` for the
    ``"skill_reconciliation"`` phase so warnings surface in
    ``--output json`` runs.
    """
    kept: list[SkillSpec] = []
    dropped: list[SkillSpec] = []
    for spec in specs:
        if spec.harness_alias and spec.harness_alias not in runner.supported_harness_aliases:
            dropped.append(spec)
            continue
        kept.append(spec)
    if dropped and on_drop is not None:
        on_drop(role, dropped)
    return kept
