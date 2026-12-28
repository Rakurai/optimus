"""The store writer: record iterations and their artifacts, and decide no lifecycle.

One card per iteration at `iterations/<id>.json`; the recorded copy of an artifact at
`artifacts/<id>/<name>` and its editable export at `exports/<id>/<name>`. The writer validates
before it writes, so a refused call changes nothing, and it takes no lock.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from clo.core.project_store import (
    INITIAL_ID,
    ProjectRecordError,
    artifact_copy_path,
    artifact_export_path,
    copy_source,
    load_record,
    overlaps_folder,
    store_record,
    write_atomic,
)
from clo.models.caller import Assignment, History, Iteration
from clo.models.plugin import Identity
from clo.models.project import IterationCard, IterationUpdate

ITERATIONS_DIR = "iterations"
PAGE_SIZE = 20
_ITERATION_ID = re.compile(r"i[1-9][0-9]*")


class UnknownBranchError(Exception):
    """The branch is not in the root record."""

    def __init__(self, branch: str) -> None:
        super().__init__(f"Branch '{branch}' does not exist.")
        self.field = "branch"


class UnknownIterationError(Exception):
    """No accepted iteration has this ID (an exploration ID never names one)."""

    def __init__(self, iteration: str) -> None:
        super().__init__(f"Iteration '{iteration}' does not exist.")


class ArtifactCopyError(Exception):
    """An artifact copy or export could not be made; the message names the path."""


class ArtifactAlreadyRecordedError(Exception):
    """The iteration already has a recorded artifact, which is never replaced."""

    def __init__(self, iteration: str, name: str) -> None:
        super().__init__(f"Iteration '{iteration}' already has the recorded artifact '{name}'.")


class InvalidUpdateError(Exception):
    """The update would leave a card inconsistent."""


class MalformedIdError(Exception):
    """An ID is neither an iteration ID nor an exploration ID."""

    def __init__(self, value: str) -> None:
        super().__init__(f"'{value}' is not an iteration or exploration ID.")
        self.field = "id"


class PageOutOfRangeError(Exception):
    """A history page past the last one."""

    def __init__(self, page: int, last: int) -> None:
        super().__init__(f"Page {page} is past the last page, {last}.")
        self.field = "page"


def card_path(root: Path, iteration: str) -> Path:
    """The card file of an iteration: `iterations/<id>.json`."""
    return root / ITERATIONS_DIR / f"{iteration}.json"


def _is_plain_name(name: str) -> bool:
    """A single path component: not empty, not `.` or `..`, no separator, not absolute."""
    return name not in {"", ".", ".."} and "/" not in name and "\\" not in name and "\0" not in name


def _read_card(root: Path, iteration: str) -> IterationCard:
    """Read an accepted iteration's card; anything else is `UnknownIterationError`."""
    path = card_path(root, iteration)
    if _ITERATION_ID.fullmatch(iteration) is None or not os.path.lexists(path):
        raise UnknownIterationError(iteration)
    try:
        card = IterationCard.model_validate_json(path.read_text())
    except (OSError, ValueError) as e:
        raise ProjectRecordError(path, str(e)) from e
    if card.id != iteration:
        raise ProjectRecordError(path, f"the card names '{card.id}', not '{iteration}'")
    if card.artifact is not None and not _is_plain_name(card.artifact):
        raise ProjectRecordError(
            path, f"the artifact name '{card.artifact}' is not a single path component"
        )
    return card


def _store_card(root: Path, card: IterationCard) -> None:
    path = card_path(root, card.id)
    path.parent.mkdir(exist_ok=True)
    write_atomic(path, card.model_dump_json(indent=2) + "\n")


def accept_iteration(
    folder: Path,
    assignment: Assignment,
    *,
    previous: str | None,
    plugin: Identity,
    started_at: datetime,
) -> str:
    """Record a new open card with the next ID and return the ID.

    The counter advances in the root record before the card is written, so a crash between them
    leaves a gap and an ID is never reused.
    """
    root = folder.resolve()
    record = load_record(root)
    if assignment.branch not in {b.name for b in record.branches}:
        raise UnknownBranchError(assignment.branch)
    if previous is not None:
        _read_card(root, previous)
    iteration = f"i{record.next_iteration}"
    card = IterationCard(
        **{name: getattr(assignment, name) for name in Assignment.model_fields},
        id=iteration,
        previous=previous,
        state="running",
        started_at=started_at,
        ended_at=None,
        phase="proposing",
        plugin=plugin,
    )
    store_record(root, record.model_copy(update={"next_iteration": record.next_iteration + 1}))
    _store_card(root, card)
    return iteration


def _staging(root: Path) -> Path:
    return root / f".staging-{uuid.uuid4().hex}"


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _make_copy(source: Path, destination: Path) -> None:
    try:
        copy_source(source, destination, None)
    except (OSError, shutil.Error) as e:
        raise ArtifactCopyError(f"Cannot copy '{source}': {e}") from e


def _place(staged: Path, final: Path) -> None:
    """Rename a staged directory to `final`, which must not exist."""
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        staged.rename(final)
    except OSError as e:
        raise ArtifactCopyError(f"Cannot place '{final}': {e}") from e


def record_artifact(folder: Path, iteration: str, candidate: Path) -> Path:
    """Record an independent copy of the whole candidate and its export; return the export path.

    The copy is staged, the export is made from the copy, both are renamed into place and the
    card names the artifact last, so a failure leaves the card without an artifact.
    """
    root = folder.resolve()
    card = _read_card(root, iteration)
    if card.artifact is not None:
        raise ArtifactAlreadyRecordedError(iteration, card.artifact)
    source = candidate.resolve()
    if not source.is_file() and not source.is_dir():
        raise ArtifactCopyError(f"Candidate '{candidate}' is not an existing file or directory.")
    if overlaps_folder(source, root):
        raise ArtifactCopyError(
            f"Candidate '{candidate}' is, contains or lies inside the project folder '{root}'."
        )
    name = source.name
    if not _is_plain_name(name):
        raise ArtifactCopyError(f"Candidate '{candidate}' has no usable base name.")
    staging = _staging(root)
    try:
        _make_copy(source, staging / "copy" / name)
        _make_copy(staging / "copy" / name, staging / "export" / name)
        for leftover in (root / "artifacts" / iteration, root / "exports" / iteration):
            _remove(leftover)
        _place(staging / "copy", artifact_copy_path(root, iteration, name).parent)
        try:
            _place(staging / "export", artifact_export_path(root, iteration, name).parent)
            _store_card(root, card.model_copy(update={"artifact": name}))
        except BaseException:
            _remove(root / "artifacts" / iteration)
            _remove(root / "exports" / iteration)
            raise
    finally:
        _remove(staging)
    return artifact_export_path(root, iteration, name)


def export_artifact(folder: Path, artifact: str) -> Path:
    """Make the editable export of "initial" or an iteration's artifact when none exists.

    An existing export, edited or not, is left alone; return its path.
    """
    root = folder.resolve()
    if artifact == INITIAL_ID:
        name = load_record(root).initial_artifact
    else:
        name = _read_card(root, artifact).artifact
    if name is None:
        raise ArtifactCopyError(f"'{artifact}' has no recorded artifact to export.")
    copy = artifact_copy_path(root, artifact, name)
    export = artifact_export_path(root, artifact, name)
    if export.exists() or export.is_symlink():
        return export
    if not copy.exists():
        raise ArtifactCopyError(f"The recorded copy '{copy}' is missing.")
    staging = _staging(root)
    try:
        _make_copy(copy, staging / name)
        try:
            export.parent.mkdir(parents=True, exist_ok=True)
            (staging / name).rename(export)
        except OSError as e:
            raise ArtifactCopyError(f"Cannot place '{export}': {e}") from e
    finally:
        _remove(staging)
    return export


def update_iteration(folder: Path, iteration: str, update: IterationUpdate) -> None:
    """Change only the fields set on `update`; the ID, start time and basis stay fixed."""
    root = folder.resolve()
    card = _read_card(root, iteration)
    changes = {name: getattr(update, name) for name in update.model_fields_set}
    changed = card.model_copy(update=changes)
    if (changed.state == "running") != (changed.ended_at is None):
        raise InvalidUpdateError(
            f"Iteration '{iteration}' would be {changed.state} with ended_at "
            f"{changed.ended_at}: a running card has no end time and any other has one."
        )
    _store_card(root, changed)


def set_current(folder: Path, branch: str, iteration: str) -> None:
    """Move a branch's `current` to the named iteration; the caller decides when."""
    root = folder.resolve()
    record = load_record(root)
    if branch not in {b.name for b in record.branches}:
        raise UnknownBranchError(branch)
    _read_card(root, iteration)
    branches = [
        b.model_copy(update={"current": iteration}) if b.name == branch else b
        for b in record.branches
    ]
    store_record(root, record.model_copy(update={"branches": branches}))


_EXPLORATION_ID = re.compile(r"e[1-9][0-9]*")


def _as_iteration(root: Path, card: IterationCard) -> Iteration:
    """The caller `Iteration` of a card, its artifact resolved to the present export path."""
    fields = {name: getattr(card, name) for name in IterationCard.model_fields}
    fields["artifact"] = (
        str(artifact_export_path(root, card.id, card.artifact))
        if card.artifact is not None
        else None
    )
    return Iteration(**fields, actions=[])


def read_iteration(folder: Path, iteration: str) -> Iteration:
    """Read one card as the caller `Iteration`; reads never write.

    A malformed ID is `MalformedIdError`; an unaccepted iteration ID and every exploration ID are
    `UnknownIterationError`.
    """
    root = folder.resolve()
    if _EXPLORATION_ID.fullmatch(iteration):
        load_record(root)
        raise UnknownIterationError(iteration)
    if _ITERATION_ID.fullmatch(iteration) is None:
        raise MalformedIdError(iteration)
    load_record(root)
    return _as_iteration(root, _read_card(root, iteration))


def _accepted_ids(root: Path) -> list[str]:
    """The IDs of the card files present, newest first; temporary files do not match."""
    directory = root / ITERATIONS_DIR
    if not directory.is_dir():
        return []
    try:
        found = [p.stem for p in directory.iterdir() if p.suffix == ".json"]
    except OSError as e:
        raise ProjectRecordError(directory, str(e)) from e
    return sorted((i for i in found if _ITERATION_ID.fullmatch(i)), key=lambda i: -int(i[1:]))


def read_history(folder: Path, branch: str, page: int = 1) -> History:
    """Read one page of a branch's cards, newest first, in pages of `PAGE_SIZE`."""
    root = folder.resolve()
    record = load_record(root)
    if branch not in {b.name for b in record.branches}:
        raise UnknownBranchError(branch)
    cards = [_read_card(root, i) for i in _accepted_ids(root)]
    mine = [card for card in cards if card.branch == branch]
    last = max(1, math.ceil(len(mine) / PAGE_SIZE))
    if page > last:
        raise PageOutOfRangeError(page, last)
    start = (page - 1) * PAGE_SIZE
    items = [_as_iteration(root, card) for card in mine[start : start + PAGE_SIZE]]
    return History(
        branch=branch, page=page, next_page=page + 1 if page < last else None, items=items
    )
