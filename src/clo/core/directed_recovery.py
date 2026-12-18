"""Resolve a directed attempt whose reply was lost, with no candidate checkout and no submission.

``recover`` re-reads the retained iteration, verifies the output location its pending attempt
claimed, rebuilds what was approved from the record and asks the platform's optional ``recover``
what it recorded for that attempt. The answer is settled by the same receipt, slot and file checks
as a run (:func:`clo.core.domain.recover`) and retained on the iteration branch under the same
identities. A lookup that cannot establish the job is a refusal that changes nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

import pydantic

from clo.adapters.base import RecoverablePlatform
from clo.adapters.base_adapter import PlatformFailure
from clo.core import domain, git_ops
from clo.core.directed import (
    AdapterLoader,
    DirectedError,
    _branch,
    _rechecked,
    _retain,
    load_iteration,
    load_local_iteration,
)
from clo.core.plugin_context import PluginPaths
from clo.core.secrets import (
    SecretsError,
    check_declarations,
    optimizer_in_policy,
    runner_environment,
)
from clo.models.directed import Attempt, Iteration
from clo.models.domain import DomainContext, Submission
from clo.models.evaluation import ExecutionConfig
from clo.models.manifest import Manifest

_ATTEMPT_ID = r"{iteration}-attempt-[0-9]{{3}}"


def _refused(reason: str) -> DirectedError:
    return DirectedError(
        "RECOVERY_REFUSED", f"{reason}; the attempt stays as recorded and nothing was submitted"
    )


def _own_leaf(project: Path, iteration_id: str, attempt_id: str) -> Path:
    """The output location ``attempt_id`` claimed, only when it is a real directory of its own.

    A missing leaf means the attempt never reached the platform's claim. A link anywhere along the
    path is not the attempt's location, so it is neither entered nor followed.
    """
    if not re.fullmatch(_ATTEMPT_ID.format(iteration=re.escape(iteration_id)), attempt_id):
        raise _refused(f"The recorded attempt '{attempt_id}' does not belong to {iteration_id}")
    current = project
    for part in ("clo", "output", iteration_id, attempt_id):
        current = current / part
        if current.is_symlink() or not current.is_dir():
            raise _refused("The attempt has no output location of its own to recover from")
    return current


def _original_manifest(project: Path, record: Iteration) -> Manifest:
    """The manifest of the selected parent, read from Git so no checkout is needed."""
    raw = git_ops.read_committed_file(record.parent.commit, "clo/manifest.json", cwd=project)
    if raw is None:
        raise _refused(f"The selected parent {record.parent.commit} holds no plugin manifest")
    try:
        manifest = Manifest.model_validate_json(raw)
    except pydantic.ValidationError:
        raise _refused("The manifest of the selected parent is not valid") from None
    policy = git_ops.read_committed_file(record.parent.commit, "clo/policy.yaml", cwd=project)
    check_declarations(manifest, optimizer_in_policy(policy.decode(errors="replace")) if policy else None)
    return manifest


def _contradiction(known: list[Submission], reported: list[Submission]) -> str | None:
    """Why ``reported`` cannot stand beside an accepted receipt this attempt already holds."""
    seen = {(r.replica, r.reference) for r in reported if r.state == "accepted"}
    for receipt in known:
        if receipt.state == "accepted" and (receipt.replica, receipt.reference) not in seen:
            return (
                f"The platform's receipts do not include the job {receipt.reference} already "
                f"recorded for replica {receipt.replica}"
            )
    return None


def _concluded(pending: Attempt, executed: domain.Executed, conflict: str | None) -> Attempt:
    """The attempt as the platform now reports it, kept uncertain when ``conflict`` names a known receipt it contradicts."""
    facts = executed.facts
    reported = facts.submissions if facts else []
    if conflict:
        both = [*pending.submissions, *(r for r in reported if r not in pending.submissions)]
        return Attempt(
            attempt_id=pending.attempt_id,
            outcome="uncertain",
            reported_settings=pending.reported_settings,
            reported_seed=pending.reported_seed,
            submissions=both,
            seeds=pending.seeds,
            outputs=pending.outputs,
            files=executed.files,
            detail=f"{conflict}. {domain.UNANSWERED}",
        )
    return Attempt(
        attempt_id=pending.attempt_id,
        outcome=executed.outcome,
        reported_settings=facts.settings if facts else None,
        reported_seed=facts.seed if facts else None,
        submissions=reported,
        seeds=facts.seeds if facts else [],
        outputs=facts.outputs if facts else [],
        files=executed.files,
        detail=executed.detail,
    )


def _current(project: Path, iteration_id: str) -> Iteration:
    record = load_iteration(project, iteration_id)
    if record is None:
        raise DirectedError("ITERATION_NOT_FOUND", f"No retained iteration '{iteration_id}'")
    return record


def recover(project: Path, iteration_id: str, load: AdapterLoader) -> Iteration:
    """Resolve the pending attempt of ``iteration_id`` from the platform's own record of its job.

    An attempt that is already settled is returned as retained, its files checked as they are now,
    and the platform is not asked. For an uncertain one the platform is asked what it recorded in
    the attempt's claimed leaf, with the original manifest, the recorded approval and the runner's
    declared values only. Nothing is resubmitted, scored or published, and earlier attempts stay.
    A report that conflicts with a receipt already held, names another job, output outside the
    leaf or an incomplete result never becomes success. When the platform cannot establish the
    job the command refuses and the record is unchanged; a journal without an acknowledgement is
    retained as still uncertain.
    """
    local = load_local_iteration(project, iteration_id)
    record = local[0] if local else load_iteration(project, iteration_id)
    if record is None:
        raise DirectedError("ITERATION_NOT_FOUND", f"No retained iteration '{iteration_id}'")
    pending = record.attempts[-1]
    if pending.outcome != "uncertain":
        return _rechecked(project, record)
    if local is None:
        raise _refused(f"{iteration_id} is not retained on a local branch")
    tip = local[1]
    leaf = _own_leaf(project, iteration_id, pending.attempt_id)
    manifest = _original_manifest(project, record)
    platform = load(manifest)
    if not isinstance(platform, RecoverablePlatform):
        raise DirectedError(
            "RECOVERY_UNSUPPORTED", f"The platform of '{manifest.id}' cannot recover an attempt"
        )
    try:
        env = runner_environment(manifest)
    except SecretsError as exc:
        raise DirectedError("SECRETS_MISSING", str(exc)) from exc
    paths = PluginPaths.from_root(project)
    config = ExecutionConfig(
        policy_path=paths.policy,
        trace_dir=paths.trace_dir,
        project_dir=project,
        run_id=record.operation_id,
        experiment_id=iteration_id,
        attempt_id=pending.attempt_id,
        experiment_dir=leaf.parent,
        output_dir=leaf,
        env=env,
    )
    context = DomainContext(
        base_commit=record.parent.commit,
        candidate_digest=record.grant.candidate_digest,
        inputs=record.inputs,
        targets=record.grant.targets,
        settings=record.reviewed_settings,
        seed=record.reviewed_seed,
        facts={},
        limits=record.grant.work,
    )
    if git_ops.resolve_commit(f"refs/heads/{_branch(iteration_id)}", cwd=project) != tip:
        return _rechecked(project, _current(project, iteration_id))
    try:
        executed = domain.recover(project, leaf, platform, manifest, config, context)
    except PlatformFailure as exc:
        raise _refused(f"The platform could not establish the attempt ({exc.message})") from None
    facts = executed.facts
    conflict = _contradiction(pending.submissions, facts.submissions if facts else [])
    final = _concluded(pending, executed, conflict)
    if final == pending:
        return _rechecked(project, record)
    done = record.model_copy(update={"attempts": [*record.attempts[:-1], final]})
    try:
        _retain(project, done, tip)
    except git_ops.RecordConflictError:
        raced = _current(project, iteration_id)
        if raced.attempts[-1].outcome == "uncertain":
            raise
        return _rechecked(project, raced)
    return done
