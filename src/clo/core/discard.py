"""Discard a branch or an ended unselected exploration by retiring its IDs in the root record.

Nothing on disk is removed: cards, artifacts and outputs stay for branches that inherited them.
The caller holds `activity.writer`.
"""

from __future__ import annotations

from pathlib import Path

from clo.core.explorations import load_search, reserved, searches
from clo.core.iteration_store import UnknownBranchError, _accepted_ids, _read_card
from clo.core.project_store import load_record, store_record


class InvalidDiscardError(Exception):
    """The target cannot be discarded; the named field is at fault."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


class ReservedError(Exception):
    """The branch is reserved by an exploration awaiting selection."""

    def __init__(self, branch: str) -> None:
        super().__init__(f"Branch '{branch}' is reserved by an exploration awaiting selection.")


def _added(existing: list[str], new: list[str]) -> list[str]:
    return existing + [i for i in dict.fromkeys(new) if i not in existing]


def discard_branch(folder: Path, name: str) -> None:
    """Retire a non-default branch with its own cards and explorations and remove the branch."""
    root = folder.resolve()
    record = load_record(root)
    if name not in {b.name for b in record.branches}:
        raise UnknownBranchError(name)
    if name == record.default_branch:
        raise InvalidDiscardError("branch", f"The default branch '{name}' cannot be discarded.")
    if reserved(root, name):
        raise ReservedError(name)
    cards = [i for i in _accepted_ids(root) if _read_card(root, i).branch == name]
    found = [s for s in searches(root) if s.branch == name]
    store_record(
        root,
        record.model_copy(
            update={
                "branches": [b for b in record.branches if b.name != name],
                "discarded_iterations": _added(
                    record.discarded_iterations, cards + [t for s in found for t in s.tries]
                ),
                "discarded_explorations": _added(
                    record.discarded_explorations, [s.id for s in found]
                ),
            }
        ),
    )


def discard_exploration(folder: Path, exploration: str) -> None:
    """Retire an ended exploration that has no selection, with its tries."""
    root = folder.resolve()
    record = load_record(root)
    search = load_search(root, exploration)
    if exploration in record.discarded_explorations:
        raise InvalidDiscardError("exploration", f"Exploration '{exploration}' is discarded.")
    if search.state == "running":
        raise InvalidDiscardError("exploration", f"Exploration '{exploration}' has not ended.")
    if search.selected is not None:
        raise InvalidDiscardError("exploration", f"Exploration '{exploration}' was applied.")
    store_record(
        root,
        record.model_copy(
            update={
                "discarded_iterations": _added(record.discarded_iterations, search.tries),
                "discarded_explorations": [*record.discarded_explorations, exploration],
            }
        ),
    )
