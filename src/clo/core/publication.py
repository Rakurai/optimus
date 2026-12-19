"""Advance ``refs/heads/main`` once with the exact tree a selected execution retained.

Execution identity and approval are the retained directed iteration's: its parent commit is the
starting commit, the named attempt must have succeeded, and the published tree is the iteration's
own ``candidate_tree`` once the producer's ``verify_candidate_tree`` accepts the record. A
publication is one commit on the actual tip whose trailers name the iteration and attempt, so the
receipt is read back from Main's first-parent history and nothing else records it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from clo.core import directed, git_ops
from clo.models.directed import Iteration
from clo.models.domain import DomainDocument

Acceptance = Literal["first", "advance"]
"""``first`` accepts the first result of a project, whose Main may hold only a marker commit;
``advance`` requires a Main that already holds a publication."""

_MAIN = "main"
_REF = f"refs/heads/{_MAIN}"
_ITERATION = "CLO-Publication-Iteration"
_ATTEMPT = "CLO-Publication-Attempt"


class Receipt(DomainDocument):
    commit: str
    parent: str
    tree: str
    iteration_id: str
    attempt_id: str


class PublicationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class CheckoutObstructed(Exception):  # noqa: N818 - name fixed by the approved interface
    """Main moved to ``receipt.commit`` but the checkout could not follow at ``paths``."""

    def __init__(self, receipt: Receipt, paths: list[str]) -> None:
        super().__init__(
            f"Main is at {receipt.commit} but the checkout could not follow: " + ", ".join(paths)
        )
        self.receipt = receipt
        self.paths = paths


def _trailers(message: str) -> dict[str, str]:
    paragraph = message.rstrip().rsplit("\n\n", 1)[-1]
    pairs = (line.partition(": ") for line in paragraph.splitlines())
    return {key: value for key, separator, value in pairs if separator}


def _publication(commit: git_ops.HistoryCommit) -> Receipt | None:
    trailers = _trailers(commit.message)
    if commit.parent is None or _ITERATION not in trailers or _ATTEMPT not in trailers:
        return None
    return Receipt(
        commit=commit.sha,
        parent=commit.parent,
        tree=commit.tree,
        iteration_id=trailers[_ITERATION],
        attempt_id=trailers[_ATTEMPT],
    )


def _publications(project: Path) -> list[Receipt]:
    commits = git_ops.first_parent_commits(_REF, cwd=project)
    return [found for commit in commits if (found := _publication(commit)) is not None]


def _recorded(
    publications: list[Receipt],
    iteration_id: str,
    attempt_id: str,
    expected_main: str,
    acceptance: Acceptance,
) -> Receipt | None:
    """The publication already made for this identity, refusing a replay that approves other content.

    The receipt's parent is the Main its approval named, and the oldest publication is the first
    acceptance, so a replay naming another Main or the other acceptance is not this approval.
    """
    for position, found in enumerate(publications):
        if (found.iteration_id, found.attempt_id) == (iteration_id, attempt_id):
            was_first = position == len(publications) - 1
            if found.parent != expected_main or was_first != (acceptance == "first"):
                raise PublicationError(
                    "IDENTITY_CONFLICT",
                    f"{attempt_id} was published from {found.parent} as "
                    f"{'first' if was_first else 'advance'}, not as this approval asks",
                )
            return found
    return None


def _tip(project: Path) -> str:
    tip = git_ops.resolve_commit(_REF, cwd=project)
    if tip is None:
        raise PublicationError("MAIN_NOT_FOUND", f"The project has no '{_MAIN}' branch")
    return tip


def _typed(acceptance: str) -> None:
    if acceptance not in ("first", "advance"):
        raise PublicationError(
            "INVALID_ACCEPTANCE", f"Acceptance must be 'first' or 'advance', not {acceptance!r}"
        )


def _guard(tip: str, publications: list[Receipt], base: str, acceptance: Acceptance) -> None:
    _typed(acceptance)
    if acceptance == "first" and publications:
        raise PublicationError("ALREADY_ESTABLISHED", "Main already holds an accepted result")
    if acceptance == "advance" and not publications:
        raise PublicationError("NOT_ESTABLISHED", "Main holds no accepted result to advance")
    if tip != base:
        raise PublicationError("STALE_BASE", f"Main is at {tip}, not at the expected {base}")


def preflight(project: Path, *, base: str, tree: str, acceptance: Acceptance) -> None:
    """Refuse a start that could no longer publish ``tree`` on ``base``. Nothing is changed."""
    _guard(_tip(project), _publications(project), base, acceptance)
    _checkout_guard(project, base, tree)


def _paths(project: Path, base: str, tree: str) -> set[str]:
    """The paths publishing ``tree`` onto ``base`` touches."""
    before = git_ops.committed_file_digests(base, cwd=project)
    try:
        after = git_ops.committed_file_digests(tree, cwd=project)
    except git_ops.GitError:
        raise PublicationError("TREE_NOT_FOUND", f"The project holds no tree {tree}") from None
    return {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}


def _checkout_guard(project: Path, base: str, tree: str) -> None:
    """Refuse when moving Main would overwrite local work or strand another worktree."""
    elsewhere = git_ops.branch_checked_out_elsewhere(_MAIN, cwd=project)
    if elsewhere:
        raise PublicationError(
            "CHECKOUT_CONFLICT",
            f"Main is checked out in another worktree: {', '.join(map(str, elsewhere))}",
        )
    if not git_ops.branch_checked_out_here(_MAIN, cwd=project):
        return
    blocked = git_ops.local_work_at(_paths(project, base, tree), cwd=project)
    if blocked:
        raise PublicationError(
            "CHECKOUT_CONFLICT", "The result would overwrite local work: " + ", ".join(blocked)
        )


def _out_of_step(project: Path, commit: str, base: str, tree: str) -> list[str]:
    """The paths the publication changes whose working file is not the published blob."""
    paths = []
    for path in sorted(_paths(project, base, tree)):
        target = project / path
        published = git_ops.read_committed_file(commit, path, cwd=project)
        present = target.is_file() and not target.is_symlink()
        if (published is None and target.exists()) or (
            published is not None and (not present or target.read_bytes() != published)
        ):
            paths.append(path)
    return paths


def _authorized(project: Path, iteration_id: str, attempt_id: str) -> Iteration:
    record = directed.load_iteration(project, iteration_id)
    if record is None:
        raise PublicationError("ITERATION_NOT_FOUND", f"No retained iteration '{iteration_id}'")
    attempt = next((a for a in record.attempts if a.attempt_id == attempt_id), None)
    if attempt is None:
        raise PublicationError(
            "ATTEMPT_NOT_FOUND", f"Iteration '{iteration_id}' has no attempt '{attempt_id}'"
        )
    if attempt.outcome != "succeeded":
        raise PublicationError(
            "NOT_SUCCEEDED", f"Attempt '{attempt_id}' ended {attempt.outcome}, not succeeded"
        )
    directed.verify_candidate_tree(project, record)
    return record


def publish(
    project: Path,
    *,
    iteration_id: str,
    attempt_id: str,
    expected_main: str,
    acceptance: Acceptance,
) -> Receipt:
    """Advance Main to the iteration's retained candidate tree, or return its receipt.

    An identity already published returns its receipt whatever Main has become since, provided the
    replay names the receipt's parent as ``expected_main`` and the acceptance it was made with;
    otherwise it is ``IDENTITY_CONFLICT``. Otherwise Main moves once, only when ``expected_main``
    is both the actual Main and the iteration's starting commit; a request that loses that race is
    ``STALE_BASE`` and the retained iteration is untouched. A record whose candidate tree is
    absent or contradicts its grant is refused with the producer's error. When Main is checked out
    its index and working tree follow, keeping edits to files the publication does not change.
    """
    _typed(acceptance)
    tip = _tip(project)
    publications = _publications(project)
    found = _recorded(publications, iteration_id, attempt_id, expected_main, acceptance)
    if found is not None:
        return found
    record = _authorized(project, iteration_id, attempt_id)
    base, tree = record.parent.commit, record.candidate_tree
    _guard(tip, publications, expected_main, acceptance)
    if expected_main != base:
        raise PublicationError(
            "STALE_BASE", f"{iteration_id} started from {base}, not the expected {expected_main}"
        )
    _checkout_guard(project, base, tree)
    message = f"Publish {iteration_id}\n\n{_ITERATION}: {iteration_id}\n{_ATTEMPT}: {attempt_id}"
    try:
        commit = git_ops.advance_branch(
            branch=_MAIN, tree=tree, expected=base, message=message, cwd=project
        )
    except git_ops.RecordConflictError:
        raced = _recorded(
            _publications(project), iteration_id, attempt_id, expected_main, acceptance
        )
        if raced is None:
            raise PublicationError("STALE_BASE", f"Main moved from {base} before publication") from None
        return raced
    published = Receipt(
        commit=commit, parent=base, tree=tree, iteration_id=iteration_id, attempt_id=attempt_id
    )
    try:
        git_ops.follow_checked_out_branch(_MAIN, old=base, new=commit, cwd=project)
    except git_ops.GitError:
        raise CheckoutObstructed(published, _out_of_step(project, commit, base, tree)) from None
    return published


def receipt(project: Path, *, iteration_id: str, attempt_id: str) -> Receipt | None:
    """The publication Main's history records for this identity, or ``None`` when there is none."""
    if git_ops.resolve_commit(_REF, cwd=project) is None:
        return None
    return next(
        (
            found
            for found in _publications(project)
            if (found.iteration_id, found.attempt_id) == (iteration_id, attempt_id)
        ),
        None,
    )
