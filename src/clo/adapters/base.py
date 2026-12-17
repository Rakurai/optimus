from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel

from clo.models.abandon_envelope import ProposerCheckObjection
from clo.models.conversation import CheckContext
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

__all__ = [
    "AgentRole",
    "CheckContext",
    "PlatformAdapter",
    "ProposerCheckObjection",
]

if TYPE_CHECKING:
    from agent_framework import ContextProvider

    from clo.messages import IterationContext, RoleMessage
    from clo.models.agents import ExperimentPlan
    from clo.role_runner import RoleRunner

AgentRole = Literal[
    "patch_proposer",
    "success_evaluator",
    "failure_evaluator",
    "experiment_planner",
]


class PlatformAdapter(Protocol):
    platform_config_schema: type[BaseModel] | None
    platform_policy_schema: type[BaseModel] | None

    def prompt_fragment(self, role: AgentRole | None = None) -> str:
        """Platform guidance for the conversation's opening turn.

        The conversation loop calls this with no argument. The ``role`` argument stays only for
        the old workflow, which passes the Role it is prompting, until that workflow is removed.
        """
        ...

    def check(self, diff: str, context: CheckContext) -> list[ProposerCheckObjection]:
        """Adapter-owned Check on the candidate diff; every objection goes back to the conversation.

        Runs after the framework floor (surface, syntax) passes. ``diff`` is the unified diff of
        the candidate against the measured parent, additions and deletions included. Return
        ``[]`` when the candidate passes. Each returned objection is sent back to the conversation
        as feedback and counts against ``proposer_check_retry_cap``.
        """
        ...

    def context_provider(
        self, role: AgentRole, ctx: IterationContext, msg: RoleMessage
    ) -> ContextProvider | None:
        """Return an optional :class:`ContextProvider` for ``role``'s LLM call.

        The framework calls this once per Role invocation with the typed
        inbound message (:class:`~clo.messages.IterationInput` for the
        planner, :class:`~clo.messages.PlanResult` /
        :class:`~clo.messages.RepairRequest` for the proposer,
        :class:`~clo.messages.EvalOutput` for the success evaluator,
        :class:`~clo.messages.RouterOutput` for the failure evaluator).
        Adapters dispatch on ``role`` and the ``msg`` type to contribute
        per-Role per-iteration prompt material; returning ``None`` means
        no extra context.

        The :class:`~clo.adapters.base_adapter.BasePlatformAdapter`
        default returns ``None`` for every Role.
        """
        ...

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

    def describe_runner_output(self, output: RunnerOutput) -> str:
        """Render the platform-specific portion of the failure-evaluator prompt.

        The failure_evaluator agent diagnoses why a run produced no comparable
        output. *What* the runner emitted is platform-specific: a CLI
        subprocess produces an exit code and stdout/stderr; a node-graph
        media-generation run produces per-replica decoded flags and a
        ``runner_error`` artifact; a future remote-API runner might produce
        HTTP status codes and a
        response body. Adapters render the prose the failure_evaluator needs
        without optimus core reaching past the adapter boundary into
        adapter-specific :class:`RunnerOutput` fields.

        The default in :class:`~clo.adapters.base_adapter.BasePlatformAdapter`
        renders ``stdout``/``stderr`` (the only fields the framework
        guarantees) plus an ``artifacts`` summary. Adapters with richer
        output shape — like the built-in
        :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter` (which
        adds ``exit_code``) — override this to surface what their failure
        modes actually look like.
        """
        ...

    def proposer_precheck(
        self, diff_text: str, ctx: IterationContext
    ) -> list[ProposerCheckObjection]:
        """Adapter-owned mechanical pre-check on the unified diff.

        Invoked from the proposer's Check stage after the optimus-owned
        framework-floor surface + syntax checks pass and before the
        adversarial proposer-critic LLM runs. Returning a non-empty list
        contributes objections to the proposer's Feedback on the next
        attempt; returning ``[]`` lets the proposer's Check stage proceed
        to the critic.

        ``diff_text`` is the unified diff of the iteration worktree against
        the iteration baseline (``git diff <baseline>``). The default in
        :class:`~clo.adapters.base_adapter.BasePlatformAdapter` returns ``[]``.

        Adapters cannot suppress the framework-floor checks (surface +
        syntax) — those rules are the framework's contract with the
        proposer agent. Adapters add to them rather than override them.
        """
        ...

    def proposer_check(
        self,
        diff_text: str,
        ctx: IterationContext,
        plan: ExperimentPlan,
        prior_failed_attempts: int,
    ) -> str | None:
        """Umbrella Check-stage hook for the proposer Role (PRD #16 Slice 4).

        Called from inside the proposer Role's loop after the
        framework-floor mechanical checks (surface + syntax) and the
        adapter's :meth:`proposer_precheck` both pass. Adapters that need
        to surface deeper concerns — typically by spawning their own
        proposer-critic LLM — combine those concerns with any other
        adapter-owned rules and return a single advisory feedback string.

        Return value:
            * ``None`` — Check passes; the loop hands the patch off to the
              runner via the ``ProposerOutput → runner`` edge.
            * ``str`` — A free-prose feedback message that becomes the
              proposer's Feedback on its next attempt. The string is
              advisory (not parsed); shape it however helps the proposer.

        ``prior_failed_attempts`` is the count of in-loop retries that
        have already happened in this iteration (mechanical + critic share
        one budget). The :class:`~clo.adapters.base_adapter.BasePlatformAdapter`
        default returns ``None`` — no platform-specific rules.
        """
        ...

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult: ...

    def role_runner(self, role: AgentRole) -> RoleRunner:
        """Resolve which :class:`~clo.role_runner.RoleRunner` runs ``role``.

        Called once per Role at chain start; the framework caches the result
        on the adapter instance for the chain's lifetime. The default in
        :class:`~clo.adapters.base_adapter.BasePlatformAdapter` returns a
        lazily-cached :class:`~clo.role_runner.DefaultRoleRunner` per Role.

        Adapters override this to delegate specific Roles to alternate
        runners (Claude CLI harness, Ollama, …) without rippling into the
        workflow graph (ADR-0006).
        """
        ...

    def post_process(
        self, role: AgentRole, ctx: IterationContext, agent_output: BaseModel
    ) -> BaseModel:
        """Transform an agent's structured output before it is emitted.

        Invoked at every agent executor's emit point (all six roles), after
        the role's pydantic value is constructed and before it crosses the
        executor boundary. The default in
        :class:`~clo.adapters.base_adapter.BasePlatformAdapter` is the identity
        function.

        Adapters typically dispatch on ``role`` to apply selective behavior
        — e.g. PII scrubbing only for ``success_evaluator`` and
        ``failure_evaluator`` outputs, leaving planner/proposer outputs
        untouched. Returning a non-identity transform for every role is
        almost always wrong: evaluator and planner outputs feed
        downstream logic that may rely on agent-supplied structure.

        The hook is the optimus-side enforcement point for the
        "commits carry insights, not logs" invariant on the durable commit
        envelope (see ``ExecutionConfig`` docstring).
        """
        ...
