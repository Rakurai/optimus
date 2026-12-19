from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from clo.models.conversation import CheckContext, CheckObjection
from clo.models.domain import Blocker, DomainPreparation, PreparationContext
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

__all__ = [
    "BootstrapPlatform",
    "CheckContext",
    "CheckObjection",
    "DomainPlatform",
    "ExecutablePlatform",
    "PlatformAdapter",
    "RecoverablePlatform",
    "RequestEditor",
    "StructuralPlatform",
]


@runtime_checkable
class DomainPlatform(Protocol):
    """Optional capability to prepare a candidate for one domain execution. Names and shapes are
    provisional until the consumer comparison settles the boundary."""

    def prepare(self, candidate_dir: Path, context: PreparationContext) -> DomainPreparation:
        """Validate ``candidate_dir`` and describe what executing it would do. Runs nothing.

        ``candidate_dir`` is a checkout of the candidate. When ``context.base_commit`` is set,
        read the version it changes with Git through that checkout and name the actual domain
        effects in ``targets``. Return a problem the platform cannot run past as a blocker rather
        than guessing an alternative. Execute the prepared candidate with
        :meth:`PlatformAdapter.run`.
        """
        ...


@runtime_checkable
class RequestEditor(Protocol):
    """Optional capability to apply a literal request. A platform whose editor is a model has no
    use for it."""

    def apply_request(self, request: dict[str, object], candidate_dir: Path) -> list[Blocker]:
        """Make the requested change in ``candidate_dir``, a throwaway checkout of the base.

        Return ``[]`` when the change was made. When an explicit constraint prevents the exact
        edit, change nothing and return a blocker whose message names that constraint; the caller
        shows it to the operator and neither prepares, authorizes nor submits the candidate. A
        platform error is raised, never returned as a blocker.
        """
        ...


@runtime_checkable
class ExecutablePlatform(Protocol):
    """The one execution entry point of :class:`PlatformAdapter`, for a caller that must know a
    platform has it before it commits to anything."""

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        """Execute the plugin; see :meth:`PlatformAdapter.run`."""
        ...


@runtime_checkable
class RecoverablePlatform(Protocol):
    """Optional capability to report what the platform recorded for an attempt whose reply was lost.
    Provisional like :class:`DomainPlatform`."""

    def recover(self, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        """Report the attempt ``config.attempt_id`` claimed in ``config.output_dir``. Never submits.

        There is no candidate checkout. Establish the platform's job from what the attempt itself
        recorded in its leaf and look it up. Raise a :class:`PlatformFailure` when the job cannot
        be established or the platform cannot be asked, and report ``uncertain`` when the attempt
        recorded an intent to submit but never a job. ``config.domain`` holds what was approved.
        """
        ...


@runtime_checkable
class BootstrapPlatform(Protocol):
    """Optional capability to supply the manifest of an empty project. An adapter without it stays
    a valid :class:`PlatformAdapter`; starting a project on its platform is refused."""

    def bootstrap(self, project_name: str) -> Manifest:
        """Return the initial manifest for ``project_name``, in memory.

        Write nothing: no file, no platform state. The manifest must declare this platform in
        ``platform`` and pass the ordinary manifest declaration checks.
        """
        ...


@runtime_checkable
class StructuralPlatform(Protocol):
    """Optional capability to declare the extra paths an explicit structural review may change. An
    adapter without it stays a valid :class:`PlatformAdapter`; a structural review is refused."""

    def structural_paths(self) -> list[str]:
        """Return the paths, beyond the manifest's editable surface, that a structural change may
        write.

        Declare them independently of any candidate: never derive them from changed files,
        inferred targets or an edited manifest. Only an explicit structural review offers them.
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

        A platform that offers :class:`DomainPlatform` receives what the caller approved in
        ``config.domain`` and reports what it did in ``RunnerOutput.execution``. Submit at most
        once per execution and never resubmit after an unanswered submission.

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
