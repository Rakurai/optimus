"""What a search adds to the shared domain steps: a candidate's grant check and its settled run.

The baseline and every candidate of a search reach a platform that offers domain preparation
through :func:`check` and :func:`run`, the same steps a directed run takes in :mod:`clo.core.domain`.
:func:`check` prepares the candidate and compares its actual effects with the caller's grant before
it reads any blocker the platform reported. :func:`run` executes once and refuses to pass on an
outcome that is not known: a submission that may have been accepted halts the run and is never
resubmitted.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path

from clo.adapters.base import DomainPlatform, ExecutablePlatform, PlatformAdapter
from clo.adapters.base_adapter import PlatformFailure
from clo.core import domain
from clo.core.git_ops import snapshot_surface
from clo.core.plugin_context import PluginError
from clo.models.attempt_record import AttemptRecord
from clo.models.directed import Attempt
from clo.models.domain import DomainContext, DomainPreparation, Work
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from clo.models.policy import Policy, SearchGrant, WorkLimits


class GrantUnsupportedError(PluginError):
    def __init__(self) -> None:
        super().__init__(
            "GRANT_UNSUPPORTED",
            "The policy sets grant, but the platform does not prepare candidates, so nothing "
            "could compare a candidate's effects with it. Remove grant or use a platform that "
            "offers domain preparation",
        )


def require_supported(adapter: PlatformAdapter, policy: Policy) -> None:
    """Refuse a grant the platform cannot be held to, before any platform code runs for a candidate."""
    if policy.grant is not None and not isinstance(adapter, DomainPlatform):
        raise GrantUnsupportedError


@dataclass(frozen=True)
class Checked:
    """A prepared candidate. ``objections`` is empty exactly when ``context`` is set."""

    objections: list[str]
    context: DomainContext | None
    tree: str
    """The surface tree that was prepared, which is what a run submits."""


_WORK_LABELS = (("submissions", "submission(s)"), ("replicas", "replica(s)"), ("outputs", "output(s)"))


def _beyond_work(planned: Work, limits: WorkLimits) -> list[str]:
    found: list[str] = []
    for name, label in _WORK_LABELS:
        limit = getattr(limits, name)
        if limit is not None and getattr(planned, name) > limit:
            found.append(f"{getattr(planned, name)} {label} where {limit} is granted")
    return found


def _beyond_grant(preparation: DomainPreparation, grant: SearchGrant | None) -> list[str]:
    """What the actual change affects or needs beyond ``grant``, whatever the platform thinks of it."""
    if grant is None:
        return []
    found: list[str] = []
    if grant.targets is not None:
        ungranted = domain.ungranted_targets(preparation.targets, grant.targets)
        if ungranted:
            found.append(
                "The candidate affects targets the caller's grant does not allow: "
                + ", ".join(ungranted)
            )
    if grant.work is not None:
        over = _beyond_work(preparation.expected_work, grant.work)
        if over:
            found.append(
                "The candidate needs more work than the caller's grant allows: " + "; ".join(over)
            )
    return found


def check(
    platform: DomainPlatform,
    directory: Path,
    *,
    project: Path,
    base: str,
    manifest: Manifest,
    policy: Policy,
) -> Checked:
    """Prepare the candidate in ``directory`` against ``base`` and judge it.

    ``project`` is the original project, where inputs live. The caller's grant is compared with
    the platform's account of the actual change first, then the platform's own blockers and the
    inputs it names are added, so a ready candidate is not thereby granted. A platform that
    changes the candidate while preparing it is a :class:`PlatformFailure`: what was checked must
    be what is submitted.
    """
    tree = snapshot_surface(directory, manifest.surface, parent=base)
    context = domain.preparation_context(project, base, manifest, policy.platform_policy)
    preparation = domain.prepare(platform, directory, context)
    if snapshot_surface(directory, manifest.surface, parent=base) != tree:
        raise PlatformFailure("the preparer changed the candidate while checking it")
    inputs, input_blockers = domain.input_identities(project, preparation.inputs)
    objections = _beyond_grant(preparation, policy.grant) + [
        f"[{b.code}] {b.message}" for b in [*input_blockers, *preparation.blockers]
    ]
    if objections:
        return Checked(objections=objections, context=None, tree=tree)
    approved = DomainContext(
        base_commit=base,
        candidate_digest=tree,
        inputs=inputs,
        targets=preparation.targets,
        settings=preparation.settings,
        seed=preparation.seed,
        facts=preparation.facts,
        limits=preparation.expected_work,
    )
    return Checked(objections=[], context=approved, tree=tree)


RECORD_NAME = ".clo-attempt.json"
"""Optimus's own file in an attempt's output leaf. A platform that already wrote this name keeps it."""


def _keep(config: ExecutionConfig, context: DomainContext, executed: domain.Executed) -> None:
    """Write what was approved and how the attempt ended into its output leaf, if it has one.

    A leaf the platform never claimed is not created here: that would refuse its own claim later.
    """
    leaf = config.output_dir
    if leaf is None or config.attempt_id is None or not leaf.is_dir():
        return
    facts = executed.facts
    attempt = Attempt(
        attempt_id=config.attempt_id,
        outcome=executed.outcome,
        reported_settings=facts.settings if facts else None,
        reported_seed=facts.seed if facts else None,
        submissions=facts.submissions if facts else [],
        seeds=facts.seeds if facts else [],
        outputs=facts.outputs if facts else [],
        files=executed.files,
        detail=executed.detail,
    )
    record = AttemptRecord(approved=context, attempt=attempt)
    with contextlib.suppress(FileExistsError), (leaf / RECORD_NAME).open("x") as handle:
        handle.write(record.model_dump_json(indent=2) + "\n")


@dataclass(frozen=True)
class Ran:
    """An execution whose outcome is known. ``failed`` is a failure the platform reported or a
    success claim its receipts contradict; ``detail`` says which. A settled partial batch is not
    ``failed``: the caller asks the platform whether its output is comparable."""

    output: RunnerOutput
    failed: bool
    detail: str | None


def run(
    platform: ExecutablePlatform,
    context: DomainContext,
    directory: Path,
    *,
    project: Path,
    manifest: Manifest,
    config: ExecutionConfig,
) -> Ran:
    """Execute the prepared candidate once and settle how it ended.

    An outcome that is not known (an unanswered or unacknowledged submission, an excess or
    malformed receipt, a raised exception) raises :class:`PlatformFailure`, so the caller halts
    with whatever the attempt left. Nothing here retries or enqueues a second submission.
    """
    executed = domain.execute(project, config.output_dir, platform, directory, manifest, config, context)
    _keep(config, context, executed)
    if executed.output is None or executed.outcome not in ("succeeded", "partial", "failed"):
        raise PlatformFailure(executed.detail or domain.UNANSWERED)
    return Ran(output=executed.output, failed=executed.outcome == "failed", detail=executed.detail)
