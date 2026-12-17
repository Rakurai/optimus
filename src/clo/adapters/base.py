from __future__ import annotations

from pathlib import Path
from typing import Literal, Protocol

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

        The conversation loop calls this with no argument. The ``role`` argument stays so an
        adapter that overrides the hook with that signature still type-checks.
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

    def scaffold_check(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        """Static plugin-scaffold check (file existence, basic shape).

        Run by the ``clo scaffold-check`` CLI subcommand on a plugin directory
        before any optimization run, and at run start. Distinct from the
        per-iteration Check stage (``check``):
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
        them. Readers of the output distinguish these cases when
        diagnosing runtime failures.
        """
        ...

    def has_comparable_output(self, output: RunnerOutput) -> bool: ...

    def describe_runner_output(self, output: RunnerOutput) -> str:
        """Render the platform-specific description of a run's output.

        The description explains why a run produced no comparable
        output. *What* the runner emitted is platform-specific: a CLI
        subprocess produces an exit code and stdout/stderr; a node-graph
        media-generation run produces per-replica decoded flags and a
        ``runner_error`` artifact; a future remote-API runner might produce
        HTTP status codes and a
        response body. Adapters render the prose a reader needs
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

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest
    ) -> EvaluationResult: ...
