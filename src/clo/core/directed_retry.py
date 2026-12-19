"""Start a distinct attempt under the same iteration after a known failure, on fresh authority.

``retry`` accepts only the iteration's latest attempt and only when its outcome is ``failed``. The
review and grant must be the very documents the iteration was authorized with, so the retried
content, parent, inputs, limits and scope are the original ones, and they pass the same checks as
a first run against the project as it is now. The next attempt is claimed on the record read at
the tip it was read at, before the platform is called; every earlier attempt stays as retained. A
repeated command finds its attempt already claimed and starts nothing.
"""

from __future__ import annotations

from pathlib import Path

from clo.core import git_ops
from clo.core.directed import (
    AdapterLoader,
    DirectedError,
    _check_starting_point,
    _parse,
    _rechecked,
    _request_digest,
    begin,
    load_iteration,
    load_local_iteration,
    pending_attempt,
    verify_candidate_tree,
)
from clo.models.directed import DirectedReview, Grant, Iteration


def _refused(code: str, reason: str) -> DirectedError:
    return DirectedError(code, f"{reason}; nothing was submitted")


def retry(
    project: Path,
    iteration_id: str,
    attempt_id: str,
    review_doc: dict[str, object],
    grant_doc: dict[str, object],
    load: AdapterLoader,
) -> Iteration:
    """Run ``attempt_id``'s successor once if that attempt is the latest and known to have failed.

    An attempt that already has a successor is not retried again: the retained iteration is
    returned, its files checked as they are now, and the platform is not called. An uncertain,
    succeeded or unsubmitted attempt is refused, and so is a review or grant that is not the one
    the iteration was authorized with or no longer holds against the project's head and inputs.
    """
    reviewed = _parse(DirectedReview, review_doc, "REVIEW_INVALID")
    grant = _parse(Grant, grant_doc, "GRANT_INVALID")
    local = load_local_iteration(project, iteration_id)
    if local is None:
        if load_iteration(project, iteration_id) is None:
            raise DirectedError("ITERATION_NOT_FOUND", f"No retained iteration '{iteration_id}'")
        raise _refused(
            "RETRY_REFUSED", f"{iteration_id} is not retained on a local branch to retry from"
        )
    record, tip = local
    verify_candidate_tree(project, record)
    if _request_digest(review_doc, grant_doc) != record.request_digest:
        raise _refused(
            "RETRY_REQUEST_CHANGED",
            f"The review and grant are not the ones {iteration_id} was authorized with; "
            "a different request needs a new operation",
        )
    known = [a.attempt_id for a in record.attempts]
    if attempt_id not in known:
        raise _refused("RETRY_REFUSED", f"{iteration_id} has no attempt '{attempt_id}'")
    latest = record.attempts[-1]
    if attempt_id != latest.attempt_id:
        return _rechecked(project, record)
    if latest.outcome != "failed":
        raise _refused(
            "RETRY_REFUSED",
            f"Attempt '{attempt_id}' is {latest.outcome}; only a known failure can be retried",
        )
    _check_starting_point(project, reviewed, grant)
    claimed = len(record.attempts)

    def claim_of(_now: DirectedReview) -> Iteration:
        return record.model_copy(
            update={"attempts": [*record.attempts, pending_attempt(iteration_id, claimed + 1)]}
        )

    def lost(conflict: git_ops.RecordConflictError) -> Iteration:
        raced = load_iteration(project, iteration_id)
        if raced is None or len(raced.attempts) <= claimed:
            raise conflict
        return _rechecked(project, raced)

    done = begin(project, reviewed, review_doc, grant, load, claim_of, tip, lost)
    return _rechecked(project, done)
