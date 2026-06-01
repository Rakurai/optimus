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
from typing import TYPE_CHECKING

from pydantic import BaseModel

from clo.adapters.base import AgentRole, ProposerCheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

if TYPE_CHECKING:
    from agent_framework import ContextProvider

    from clo.messages import (
        AbandonSignal,
        EvalOutput,
        FailureEvalOutput,
        IterationContext,
        IterationInput,
        PlanResult,
        RepairRequest,
        RouterOutput,
        SuccessEvalOutput,
    )
    from clo.models.agents import ExperimentPlan
    from clo.role_runner import RoleRunner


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

    def context_provider_for_memory_summarizer(
        self,
        _ctx: IterationContext,
        _msg: SuccessEvalOutput | FailureEvalOutput | AbandonSignal,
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
        """Return a :class:`DefaultRoleRunner` (lazily cached per Role)."""
        from clo.role_runner import DefaultRoleRunner

        if role not in self._runner_cache:
            # Use the kebab-case role identifier as the agent display name —
            # it's what observability tooling and ADR-0003 test mocks key on.
            self._runner_cache[role] = DefaultRoleRunner(agent_name=role.replace("_", "-"))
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
