"""Integrate a finished branch into a target as one squashed commit, then delete the branch.

No model, render, evaluation or policy is involved. Every refusal comes before the first write.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from clo.core.git_ops import (
    branch_exists,
    branch_tip,
    commit_experiment,
    delete_branch,
    is_ancestor,
    latest_output_card,
    refuse_any_checkout,
    refuse_dirty_checkout,
    refuse_other_checkout,
    repo_root,
    tree_of,
)
from clo.core.project_lock import project_lock

SUBJECT_LIMIT = 60


class IntegrateError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Integrated:
    commit_sha: str
    into: str
    deleted_branch: str
    output_subpath: str


def integrate(base: Path, branch: str, into: str, message: str) -> Integrated:
    """Squash ``branch`` onto ``into`` as one card-shaped commit and delete ``branch``.

    The commit has ``into``'s tip as its only parent and ``branch``'s tip tree. Its record fields
    are those of the latest result card ``branch`` adds, so a result that was never rendered is
    refused. Raises :class:`IntegrateError`, the checkout errors of ``git_ops`` and
    ``BranchMovedError`` when the target cannot move; the branch is kept in that case.
    """
    if not message.strip():
        raise IntegrateError("MESSAGE_REQUIRED", "The message must say what the result does")
    root = repo_root(base)
    with project_lock(root):
        for name in (branch, into):
            if not branch_exists(name, cwd=root):
                raise IntegrateError("BRANCH_NOT_FOUND", f"Branch not found: {name}")
        tip = branch_tip(branch, cwd=root)
        target = branch_tip(into, cwd=root)
        if is_ancestor(tip, target, cwd=root):
            raise IntegrateError(
                "NOTHING_TO_INTEGRATE", f"Branch {branch} adds nothing to {into}"
            )
        if not is_ancestor(target, tip, cwd=root):
            raise IntegrateError(
                "TARGET_MOVED", f"{into} is not an ancestor of {branch}: the target moved"
            )
        refuse_dirty_checkout(into, cwd=root)
        refuse_any_checkout(branch, cwd=root)
        refuse_other_checkout(into, cwd=root)
        latest = latest_output_card(branch, into, cwd=root)
        tree = tree_of(tip, cwd=root)
        if latest is None or latest[1] != tree:
            raise IntegrateError(
                "NOT_RENDERED",
                f"The tip of {branch} is not the tree its latest result was rendered from",
            )
        card = latest[0]
        first_line = message.strip().splitlines()[0]
        sha = commit_experiment(
            run_id=card.run_id,
            experiment_id=card.experiment_id,
            hypothesis=message,
            primary_metric=card.primary_metric,
            primary_after=card.primary_after,
            metrics_after=card.metrics_after,
            constraints=card.constraints,
            evidence_ref=card.evidence_ref,
            output_subpath=card.output_subpath,
            subject=f"clo-integrate: {first_line[:SUBJECT_LIMIT]}",
            branch=into,
            tip=target,
            tree=tree,
            cwd=root,
        )
        delete_branch(branch, tip, cwd=root)
        return Integrated(sha, into, branch, card.output_subpath)
