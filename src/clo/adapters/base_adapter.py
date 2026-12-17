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
from pathlib import Path

from pydantic import BaseModel

from clo.adapters.base import AgentRole, ProposerCheckObjection
from clo.models.conversation import CheckContext
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

RUNNER_STREAM_TRACE_LIMIT = 500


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

    def prompt_fragment(self, _role: AgentRole | None = None) -> str:
        return ""

    def check(self, _diff: str, _context: CheckContext) -> list[ProposerCheckObjection]:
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

        The run loop branches on this: ``True`` scores the output with
        ``evaluate``; ``False`` takes the failure path.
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
