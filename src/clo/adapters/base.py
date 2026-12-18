from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from clo.models.conversation import CheckContext, CheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

__all__ = [
    "CheckContext",
    "CheckObjection",
    "DirectedExecutor",
    "DirectedPlatform",
    "PlatformAdapter",
]


@runtime_checkable
class DirectedPlatform(Protocol):
    """Optional capabilities for reviewing one exact change. An adapter that lacks them still
    satisfies :class:`PlatformAdapter`. Names and shapes are provisional until the consumer
    comparison settles the boundary."""

    def apply_request(self, request: dict[str, object], candidate_dir: Path) -> None:
        """Make the requested change in ``candidate_dir``, a throwaway checkout of the base."""
        ...

    def validate_candidate(self, candidate_dir: Path) -> list[dict[str, str]]:
        """Return ``{"code", "message"}`` problems that make the candidate unfit to run."""
        ...

    def plan_execution(self, candidate_dir: Path) -> dict[str, object]:
        """Report ``inputs`` (slot to project-relative path), ``settings``, ``seed``,
        ``expected_work`` and ``blockers`` for executing the candidate. Runs nothing."""
        ...


@runtime_checkable
class DirectedExecutor(Protocol):
    """Optional capability to execute a reviewed candidate once. Separate from
    :class:`DirectedPlatform` so a platform that only reviews stays valid. Name and shape are
    provisional until the consumer comparison settles the boundary."""

    def execute(
        self, candidate_dir: Path, project_dir: Path, config: ExecutionConfig
    ) -> dict[str, object]:
        """Submit the candidate in ``candidate_dir`` and report ``outcome``, ``settings``,
        ``seed``, ``submissions`` and project-relative ``files``.

        ``config`` carries the retained operation (``run_id``), iteration (``experiment_id``) and
        attempt identities and the output leaf to claim with ``claim_output_leaf``. Never
        resubmit: Optimus never calls this twice for one attempt.
        """
        ...


class PlatformAdapter(Protocol):
    platform_config_schema: type[BaseModel] | None
    platform_policy_schema: type[BaseModel] | None

    def prompt_fragment(self) -> str:
        """Platform guidance for the conversation's opening turn."""
        ...

    def check(self, diff: str, context: CheckContext) -> list[CheckObjection]:
        """Adapter-owned Check on the candidate diff; every objection goes back to the conversation.

        Runs after the framework floor (surface, syntax) passes. ``diff`` is the unified diff of
        the candidate against the measured parent, additions and deletions included. Return
        ``[]`` when the candidate passes. Each returned objection is sent back to the conversation
        as feedback and counts against ``check_retry_cap``.
        """
        ...

    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        """Static plugin-scaffold check (file existence, basic shape).

        ``env`` holds the names the manifest lists under ``secrets.scaffold`` that are set, for a
        platform that probes its endpoint. Nothing else of the caller's environment is passed; an
        unset name is absent, never a failure.

        Run by the ``clo scaffold-check`` CLI subcommand on a plugin directory
        before any optimization run, and at run start. Distinct from the
        per-iteration Check stage (``check``):
        scaffold_check inspects the plugin's authored layout, not a candidate
        diff.
        """
        ...

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        """Execute the plugin and return its output, including a captured trace.

        ``config`` is the context of this execution (identity, project, policy, output leaf,
        runner ``env``); see :class:`~clo.models.evaluation.ExecutionConfig`. Claim
        ``config.output_dir`` with :func:`~clo.adapters.base_adapter.claim_output_leaf`.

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
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        """Score ``output``. ``config`` is the context of the execution that produced it, with
        ``env`` holding what the evaluator declared."""
        ...
