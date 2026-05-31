from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel

from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.experiment import ExperimentRecord
from clo.models.manifest import Manifest

if TYPE_CHECKING:
    from agent_framework import ContextProvider

    from clo.models.policy import Policy

AgentRole = Literal[
    "patch_proposer",
    "validator",
    "success_evaluator",
    "failure_evaluator",
    "experiment_planner",
    "memory_summarizer",
]


class ProposerCheckObjection(BaseModel):
    """Objection emitted by an adapter's ``proposer_precheck`` hook (and by
    the framework-floor mechanical pre-check rendered through the same shape).

    Schema is intentionally minimal: ``severity`` + ``message``. Platform
    adapters render any structured detail (frozen-key violations, freeze-list
    drift, node renumber) into ``message``. ``high`` severity blocks the
    proposer; medium/low are recorded but do not stop progression.
    """

    severity: Literal["high", "medium", "low"]
    message: str


@dataclass(frozen=True)
class RunContext:
    """Per-iteration context passed to PlatformAdapter.context_provider."""

    manifest: Manifest
    policy: Policy
    history: list[ExperimentRecord] = field(default_factory=list)
    iteration_index: int = 0
    repair_attempts: int = 0


class PlatformAdapter(Protocol):
    platform_config_schema: type[BaseModel] | None
    platform_policy_schema: type[BaseModel] | None

    def prompt_fragment(self, role: AgentRole) -> str: ...

    def context_provider(
        self, role: AgentRole, ctx: object, run: RunContext
    ) -> ContextProvider | None: ...

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        """Static plugin-scaffold check (file existence, basic shape).

        Run by the ``clo scaffold-check`` CLI subcommand on a plugin directory
        before any optimization run, and at run start. Distinct from the
        proposer's Check stage (``proposer_precheck`` / ``proposer_check``):
        scaffold_check inspects the plugin's authored layout, not a candidate
        diff.
        """
        ...

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        """Execute the plugin and return its output, including a captured trace.

        The runner owns trace capture for the execution window: it is the
        only component holding a live handle on the executing process, so
        log capture cannot be deferred to the evaluator. Adapters MUST
        populate ``RunnerOutput.stdout`` and ``RunnerOutput.stderr`` with
        the captured streams (use ``""`` if the process produced none) or
        with ``None`` if the underlying platform genuinely cannot expose
        them. The failure_evaluator distinguishes these cases when
        diagnosing runtime failures.
        """
        ...

    def has_comparable_output(self, output: RunnerOutput) -> bool: ...

    def proposer_precheck(self, diff_text: str, run: RunContext) -> list[ProposerCheckObjection]:
        """Adapter-owned mechanical pre-check on the unified diff.

        Invoked from the proposer's Check stage after the optimus-owned
        framework-floor surface + syntax checks pass and before the
        adversarial proposer-critic LLM runs. Returning a non-empty list
        contributes objections to the proposer's Feedback on the next
        attempt; returning ``[]`` lets the proposer's Check stage proceed
        to the critic.

        ``diff_text`` is the unified diff of the iteration worktree against
        the iteration baseline (``git diff <baseline>``). The default in
        :class:`GenericPlatformAdapter` returns ``[]``.

        Adapters cannot suppress the framework-floor checks (surface +
        syntax) — those rules are the framework's contract with the
        proposer agent. Adapters add to them rather than override them.
        """
        ...

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult: ...

    def post_process(self, role: AgentRole, agent_output: BaseModel) -> BaseModel:
        """Transform an agent's structured output before it is emitted.

        Invoked at every agent executor's emit point (all six roles), after
        the role's pydantic value is constructed and before it crosses the
        executor boundary. The default in ``GenericPlatformAdapter`` is the
        identity function.

        Adapters typically dispatch on ``role`` to apply selective behavior
        — e.g. PII scrubbing only for ``success_evaluator`` and
        ``failure_evaluator`` outputs, leaving planner/proposer outputs
        untouched. Returning a non-identity transform for every role is
        almost always wrong: validator and memory_summarizer outputs feed
        downstream logic that may rely on agent-supplied structure.

        The hook is the optimus-side enforcement point for the
        "commits carry insights, not logs" invariant on the durable commit
        envelope (see ``ExecutionConfig`` docstring).
        """
        ...
