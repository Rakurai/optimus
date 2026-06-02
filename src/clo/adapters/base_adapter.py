"""Reusable base for ``PlatformAdapter`` implementations.

:class:`BasePlatformAdapter` supplies concrete no-op defaults for every
advisory hook on the :class:`~clo.adapters.base.PlatformAdapter` Protocol
and declares the four execution-contract methods (``run``, ``evaluate``,
``scaffold_check``, ``has_comparable_output``) abstract.

External adapters subclass this to inherit "pay only for what you use"
behaviour: hooks the platform doesn't care about pick up sensible defaults
automatically as the framework adds them, while the four execution-contract
methods must be overridden — a forgotten override fails at class-definition
time, not at first call.

The framework's built-in :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter`
is one concrete subclass; comfy-opt's ``ComfyOptPlatformAdapter`` is another.
"""

from __future__ import annotations

import abc
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from pydantic import BaseModel

from clo.adapters.base import AgentRole, ProposerCheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_framework import ContextProvider

    from clo.messages import (
        EvalOutput,
        IterationContext,
        IterationInput,
        PlanResult,
        RepairRequest,
        RouterOutput,
    )
    from clo.models.agents import ExperimentPlan
    from clo.role_runner import RoleRunner, SkillSpec


RUNNER_STREAM_TRACE_LIMIT = 500


def format_runner_stream(stream: str | None, *, limit: int = RUNNER_STREAM_TRACE_LIMIT) -> str:
    """Render a captured stdout/stderr stream for an agent prompt.

    Distinguishes uncaptured (``None`` → ``(not captured)``) from
    captured-empty (``""`` → ``(empty)``) so the failure_evaluator can tell
    silence from missing evidence — see :class:`RunnerOutput` docstring.

    Adapters that override :meth:`BasePlatformAdapter.describe_runner_output`
    can reuse this to render their own stdout/stderr blocks.
    """
    if stream is None:
        return "(not captured)"
    if stream == "":
        return "(empty)"
    return stream[:limit]


class BasePlatformAdapter(abc.ABC):
    """Abstract base with concrete advisory-hook defaults.

    Subclass this, override the four ``@abstractmethod`` execution-contract
    methods (``run``, ``evaluate``, ``scaffold_check``, ``has_comparable_output``),
    and selectively override advisory hooks the platform genuinely needs.
    """

    platform_config_schema: type[BaseModel] | None = None
    platform_policy_schema: type[BaseModel] | None = None

    def __init__(self) -> None:
        # Lazy per-Role cache populated on first ``role_runner(role)`` call.
        # "Once per chain" is "once per adapter instance" since ``run_loop``
        # holds one adapter per run (ADR-0006).
        self._runner_cache: dict[AgentRole, RoleRunner] = {}

    # --- advisory hooks: concrete no-op defaults ---------------------------

    def prompt_fragment(self, _role: AgentRole) -> str:
        return ""

    def context_provider_for_planner(
        self, _ctx: IterationContext, _msg: IterationInput
    ) -> ContextProvider | None:
        return None

    def context_provider_for_proposer(
        self, _ctx: IterationContext, _msg: PlanResult | RepairRequest
    ) -> ContextProvider | None:
        return None

    def context_provider_for_success_evaluator(
        self, _ctx: IterationContext, _msg: EvalOutput
    ) -> ContextProvider | None:
        return None

    def context_provider_for_failure_evaluator(
        self, _ctx: IterationContext, _msg: RouterOutput
    ) -> ContextProvider | None:
        return None

    def proposer_precheck(
        self, _diff_text: str, _ctx: IterationContext
    ) -> list[ProposerCheckObjection]:
        """No platform-specific mechanical rules by default.

        The framework-floor surface + syntax checks (in
        ``core/proposer_precheck``) run unconditionally before this hook,
        regardless of what subclasses do here.
        """
        return []

    def proposer_check(
        self,
        _diff_text: str,
        _ctx: IterationContext,
        _plan: ExperimentPlan,
        _prior_failed_attempts: int,
    ) -> str | None:
        """No platform-specific deeper-concern rules by default.

        Adapters that want an adversarial critic LLM, a domain rubric, or a
        platform contract check override this and return advisory feedback
        prose — or ``None`` to let the proposer's Check stage hand off to
        the runner.
        """
        return None

    def post_process(
        self, _role: AgentRole, _ctx: IterationContext, agent_output: BaseModel
    ) -> BaseModel:
        return agent_output

    def role_runner(self, role: AgentRole) -> RoleRunner:
        """Return a :class:`DefaultRoleRunner` (lazily cached per Role).

        For ``experiment_planner``, the returned runner wraps the default
        runner with a deterministic memory-pre-step: it projects
        ``ctx.prior_terminal`` (set by the run loop, ADR-0008) into
        ``lessons.md`` / ``failed_directions.md`` under the plugin's memory
        directory before delegating to the LLM. Subclasses that override
        the planner's runner pick up the memory write themselves; the
        framework holds no opinion about memory file format.
        """
        from clo.role_runner import DefaultRoleRunner

        if role not in self._runner_cache:
            # Use the kebab-case role identifier as the agent display name —
            # it's what observability tooling and ADR-0003 test mocks key on.
            inner = DefaultRoleRunner(agent_name=role.replace("_", "-"))
            if role == "experiment_planner":
                self._runner_cache[role] = _PlannerRunnerWithMemory(inner)
            else:
                self._runner_cache[role] = inner
        return self._runner_cache[role]

    def describe_runner_output(self, output: RunnerOutput) -> str:
        """Render stdout/stderr + an artifacts summary for the failure prompt.

        The platform-agnostic default. Adapters whose ``RunnerOutput`` carries
        meaningful platform-specific fields (e.g.
        :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter` and
        ``exit_code``) override this to surface those fields. The resulting
        string is interpolated into the failure-evaluator user prompt under
        the ``Runner output:`` heading.
        """
        artifacts_summary = (
            ", ".join(sorted(output.artifacts.keys())) if output.artifacts else "(none)"
        )
        return (
            f"  stdout: {format_runner_stream(output.stdout)}\n"
            f"  stderr: {format_runner_stream(output.stderr)}\n"
            f"  artifacts: {artifacts_summary}"
        )

    # --- execution contract: must be overridden ----------------------------

    @abc.abstractmethod
    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        """Static plugin-scaffold check (file existence, basic shape)."""
        ...

    @abc.abstractmethod
    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        """Execute the plugin and return its output, including a captured trace."""
        ...

    @abc.abstractmethod
    def has_comparable_output(self, output: RunnerOutput) -> bool:
        """Decide whether this run produced output the evaluator can score.

        The router branches on this: ``True`` routes to the success path
        (plugin evaluator + success_evaluator agent); ``False`` routes to
        the failure path (failure_evaluator agent → repair or revise).
        Platform-specific — what counts as "comparable output" depends on
        what the platform actually emits.
        """
        ...

    @abc.abstractmethod
    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult:
        """Score a run's output. Called only on the success path."""
        ...


# ----------------------------------------------------------------------
# Planner runner with deterministic memory pre-step (ADR-0008).
# ----------------------------------------------------------------------


def _project_prior_terminal_to_memory(repo_path: Path, prior_terminal: object) -> None:
    """Project the prior iteration's terminal into ``lessons.md`` / ``failed_directions.md``.

    Pure default-adapter behaviour — the framework neither defines the
    file format nor enforces this projection on external adapters. ADR-0008
    makes memory planner-internal state; this helper is what the default
    planner runner does as its pre-step before the LLM call.
    """
    # Local imports keep the layer boundary clean — adapters may not import
    # from ``messages`` at module-load time (the messages module pulls in
    # workflow types transitively).
    from clo.core.git_ops import append_failed_directions, append_lessons
    from clo.messages import AbandonSignal, FailureEvalOutput, SuccessEvalOutput
    from clo.models.agents import FailedDirection, Lesson

    if isinstance(prior_terminal, SuccessEvalOutput):
        success = prior_terminal.success_analysis
        title = f"Successful: {prior_terminal.plan.hypothesis[:50]}"
        append_lessons(repo_path, [Lesson(title=title, body=success.lesson)])
        return

    if isinstance(prior_terminal, FailureEvalOutput):
        failure = prior_terminal.failure_analysis
        revise_dir = failure.revise_direction or failure.diagnosis
        title = f"Failed: {prior_terminal.plan.hypothesis[:50]}"
        append_failed_directions(
            repo_path,
            [FailedDirection(title=title, body=failure.diagnosis, reason=revise_dir)],
        )
        return

    if isinstance(prior_terminal, AbandonSignal):
        from clo.models.abandon_envelope import envelope_diagnosis

        envelope = prior_terminal.envelope
        reason = envelope.reason
        diagnosis = envelope_diagnosis(envelope) or "(no diagnosis)"
        append_failed_directions(
            repo_path,
            [
                FailedDirection(
                    title=f"[abandoned: {reason}]",
                    body=diagnosis,
                    reason=reason,
                )
            ],
        )


class _PlannerRunnerWithMemory:
    """Wraps a :class:`RoleRunner`; threads memory writes before delegating.

    On every planner invocation, projects ``ctx.prior_terminal`` into the
    memory files (deterministic, no LLM). Then delegates to the inner
    runner. Memory is planner-internal state per ADR-0008 — there is no
    separate memory_summarizer hook; memory becomes a working cache that
    informs the next planning call.
    """

    # ``RoleRunner`` declares this as a ``ClassVar``. The inner runner's
    # alias set is fixed at construction time, so seeding it on the wrapper
    # class via ``__init_subclass__``-style assignment from ``__init__`` would
    # break the Protocol; instead we mirror the inner runner's set at the
    # class level after construction by reassigning the class attribute.
    supported_harness_aliases: ClassVar[set[str]] = set()

    def __init__(self, inner: RoleRunner) -> None:
        self._inner = inner
        # Mirror the inner runner's alias set onto the wrapper class so
        # ``reconcile_skills`` sees the same accept-list either way.
        type(self).supported_harness_aliases = set(inner.supported_harness_aliases)

    async def run_role[T: BaseModel](
        self,
        instructions: str,
        dynamic_prompt: str,
        skills: Sequence[SkillSpec],
        response_format: type[T],
        ctx: IterationContext,
    ) -> T:
        prior = getattr(ctx, "prior_terminal", None)
        if prior is not None:
            _project_prior_terminal_to_memory(ctx.repo_path, prior)
        return await self._inner.run_role(
            instructions=instructions,
            dynamic_prompt=dynamic_prompt,
            skills=skills,
            response_format=response_format,
            ctx=ctx,
        )
