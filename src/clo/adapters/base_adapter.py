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
is one concrete subclass; an external adapter targeting another platform
(e.g. a node-graph media-generation runtime) is another.
"""

from __future__ import annotations

import abc
from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import BaseModel

from clo.adapters.base import PlatformAdapter
from clo.models.conversation import CheckContext, CheckObjection
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

RUNNER_STREAM_TRACE_LIMIT = 500


class OutputClaimError(FileExistsError):
    """The output leaf of an execution was already claimed; nothing was changed."""

    code = "OUTPUT_CLAIMED"

    @property
    def message(self) -> str:
        return str(self)


class PlatformFailure(Exception):  # noqa: N818 -- named for the infrastructure it reports
    """The platform's runner or evaluator is broken, not the candidate. Raise it with a fixed
    message that holds no process output or credential.

    A result with an unusable metric or a non-comparable run is not this failure.
    """

    code = "PLATFORM_FAILED"

    @property
    def message(self) -> str:
        return str(self)


class EvaluatorFailure(PlatformFailure):
    """The evaluator did not run, exited abnormally or answered with no evaluation result."""

    code = "EVALUATOR_FAILED"


class BootstrapFailure(PlatformFailure):
    """The platform's ``bootstrap`` raised instead of returning a manifest."""

    code = "BOOTSTRAP_FAILED"


def platform_call[**P, R](
    failure: type[PlatformFailure], what: str, call: Callable[P, R], *args: P.args, **kwargs: P.kwargs
) -> R:
    """Call an adapter method, reporting any exception as ``failure``.

    An exception other than a :class:`PlatformFailure` or :class:`OutputClaimError` is reduced to
    its type name: its text may carry process output or a credential and must not reach a log or
    a diagnostic. An interrupt or cancellation is not an ``Exception`` and passes through.
    """
    try:
        return call(*args, **kwargs)
    except (PlatformFailure, OutputClaimError):
        raise
    except Exception as exc:
        raise failure(f"the {what} raised {type(exc).__name__}") from None


def evaluate_checked(
    adapter: PlatformAdapter,
    output: RunnerOutput,
    plugin_dir: Path,
    manifest: Manifest,
    config: ExecutionConfig,
) -> EvaluationResult:
    return platform_call(
        EvaluatorFailure, "evaluator", adapter.evaluate, output, plugin_dir, manifest, config
    )


def claim_output_leaf(config: ExecutionConfig) -> Path | None:
    """Claim the fresh output leaf ``config.output_dir``; ``None`` when there is none (standalone).

    Creates the leaf and its missing parents and refuses a leaf that exists, whatever it holds,
    so an earlier attempt or unrelated media is never overwritten or removed.
    """
    leaf = config.output_dir
    if leaf is None:
        return None
    leaf.parent.mkdir(parents=True, exist_ok=True)
    try:
        leaf.mkdir()
    except FileExistsError as exc:
        raise OutputClaimError(f"Output leaf already claimed: {leaf}") from exc
    return leaf


def format_runner_stream(stream: str | None, *, limit: int = RUNNER_STREAM_TRACE_LIMIT) -> str:
    """Render a captured stdout/stderr stream for an agent prompt.

    Distinguishes uncaptured (``None`` → ``(not captured)``) from
    captured-empty (``""`` → ``(empty)``) so a reader can tell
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

    # --- advisory hooks: concrete no-op defaults ---------------------------

    def prompt_fragment(self) -> str:
        return ""

    def check(self, _diff: str, _context: CheckContext) -> list[CheckObjection]:
        """No platform-specific objections by default."""
        return []

    def describe_runner_output(self, output: RunnerOutput) -> str:
        """Render stdout/stderr + an artifacts summary for the failure description.

        The platform-agnostic default. Adapters whose ``RunnerOutput`` carries
        meaningful platform-specific fields (e.g.
        :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter` and
        ``exit_code``) override this to surface those fields. The resulting
        string is interpolated into the conversation's failure feedback under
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
    def scaffold_check(
        self, plugin_dir: Path, manifest: Manifest, env: Mapping[str, str]
    ) -> list[ValidationError]:
        """Static plugin-scaffold check (file existence, basic shape); ``env`` as in the Protocol."""
        ...

    @abc.abstractmethod
    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        """Execute the plugin and return its output, including a captured trace."""
        ...

    @abc.abstractmethod
    def has_comparable_output(self, output: RunnerOutput) -> bool:
        """Decide whether this run produced output the evaluator can score.

        The run loop branches on this: ``True`` scores the output with
        ``evaluate``; ``False`` takes the failure path.
        Platform-specific — what counts as "comparable output" depends on
        what the platform actually emits.
        """
        ...

    @abc.abstractmethod
    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        """Score a run's output. Called only on the success path.

        Report a result with an unusable metric as a result (see
        :class:`~clo.models.evaluation.EvaluationResult`). Raise :class:`EvaluatorFailure` when
        the evaluator is broken; never return an empty result for that.
        """
        ...
