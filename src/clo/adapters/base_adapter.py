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
import contextlib
import os
import re
import shutil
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


CLAIMS_DIR = ".clo-claims"
"""Beside a run's experiment directories: one empty file per leaf a claim created."""
_KEPT = ".kept"


def _claims_dir(experiment_dir: Path) -> Path | None:
    claims = experiment_dir.parent / CLAIMS_DIR
    return None if claims.is_symlink() else claims


def claimed_attempts(experiment_dir: Path) -> list[int]:
    """The numbers of an experiment's attempts whose leaf a claim created, however they ended.

    Only a recorded claim is proof an attempt was this producer's; a directory that merely
    exists, whatever its name, proves nothing.
    """
    claims = _claims_dir(experiment_dir)
    if claims is None or not claims.is_dir():
        return []
    pattern = re.compile(rf"{re.escape(experiment_dir.name)}\.attempt-(\d{{3,}})")
    return [
        int(m.group(1))
        for p in claims.iterdir()
        if (m := pattern.fullmatch(p.name)) and p.is_file() and not p.is_symlink()
    ]


def _record_claim(experiment_dir: Path, attempt_id: str) -> None:
    claims = experiment_dir.parent / CLAIMS_DIR
    if claims.is_symlink():
        raise FileExistsError(str(claims))
    claims.mkdir(exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    os.close(os.open(claims / f"{experiment_dir.name}.{attempt_id}", flags, 0o600))


def revoke_attempt_claim(experiment_dir: Path, attempt_id: str) -> None:
    """Forget an attempt's claim, keeping any output, so a repeat refuses on that leaf.

    Only the empty record is removed; the next attempt then numbers from the earlier claims and
    meets a retained leaf, which is never skipped without a claim.
    """
    claims = _claims_dir(experiment_dir)
    if claims is not None:
        (claims / f"{experiment_dir.name}.{attempt_id}{_KEPT}").unlink(missing_ok=True)
        (claims / f"{experiment_dir.name}.{attempt_id}").unlink(missing_ok=True)


def retain_attempt(leaf: Path) -> None:
    """Mark a claimed leaf as evidence of a halted experiment, so cleanup never removes it."""
    claims = _claims_dir(leaf.parent)
    if claims is not None and (claims / f"{leaf.parent.name}.{leaf.name}").is_file():
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
        os.close(os.open(claims / f"{leaf.parent.name}.{leaf.name}{_KEPT}", flags, 0o600))


def discard_unretained_attempts(experiment_dir: Path) -> None:
    """Remove the claimed leaves of an interrupted experiment that no halt retained.

    A leaf without a claim, and a retained one, stay.
    """
    claims = _claims_dir(experiment_dir)
    if claims is None:
        return
    for number in claimed_attempts(experiment_dir):
        attempt_id = f"attempt-{number:03d}"
        if not (claims / f"{experiment_dir.name}.{attempt_id}{_KEPT}").exists():
            leaf = experiment_dir / attempt_id
            if not leaf.is_symlink():
                shutil.rmtree(leaf, ignore_errors=True)
            revoke_attempt_claim(experiment_dir, attempt_id)
    with contextlib.suppress(OSError):
        experiment_dir.rmdir()


def claim_output_leaf(config: ExecutionConfig) -> Path | None:
    """Claim the fresh output leaf ``config.output_dir``; ``None`` when there is none (standalone).

    Creates the leaf and its missing parents and refuses a leaf that exists, whatever it holds,
    so an earlier attempt or unrelated media is never overwritten or removed. A claim that
    succeeds is also recorded (see :func:`claimed_attempts`), so the attempt keeps its identity
    after a failure or a kill. A claim that cannot be recorded is refused and its just-created
    empty leaf removed.
    """
    leaf = config.output_dir
    if leaf is None:
        return None
    leaf.parent.mkdir(parents=True, exist_ok=True)
    try:
        leaf.mkdir()
    except FileExistsError as exc:
        raise OutputClaimError(f"Output leaf already claimed: {leaf}") from exc
    if config.experiment_dir and config.attempt_id:
        try:
            _record_claim(config.experiment_dir, config.attempt_id)
        except OSError as exc:
            leaf.rmdir()
            raise OutputClaimError(f"Output claim cannot be recorded: {leaf}") from exc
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
