"""The store writer: record iterations and their artifacts, and decide no lifecycle.

One card per iteration at `iterations/<id>.json`; the recorded copy of an artifact at
`artifacts/<id>/<name>` and its editable export at `exports/<id>/<name>`. The writer validates
before it writes, so a refused call changes nothing. It takes no lock: the caller holds `activity.writer`.
"""

from __future__ import annotations

import math
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from clo.core import activity
from clo.core.project_store import (
    INITIAL_ID,
    ArtifactCopyError,
    ProjectRecordError,
    _make_copy,
    _place,
    _remove,
    _staging,
    artifact_copy_path,
    artifact_export_path,
    load_record,
    overlaps_folder,
    restore_export,
    store_record,
    touch_watch,
    write_atomic,
)
from clo.models.caller import Assignment, Exploration, History, Iteration, Origin, Running
from clo.models.plugin import Identity
from clo.models.project import BranchRecord, IterationCard, IterationUpdate, is_plain_name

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


class InvalidBranchError(Exception):
    """A branch request names an unusable branch name or source iteration."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


class PageOutOfRangeError(Exception):
    """A history page past the last one."""

    def __init__(self, page: int, last: int) -> None:
        super().__init__(f"Page {page} is past the last page, {last}.")
        self.field = "page"


def card_path(root: Path, iteration: str) -> Path:
    """The card file of an iteration: `iterations/<id>.json`."""
    return root / ITERATIONS_DIR / f"{iteration}.json"


def _iterations_dir(root: Path) -> Path | None:
    """The `iterations` directory, or None when the project has no such entry.

    An entry that is not a readable directory is `ProjectRecordError`, never an empty history.
    """
    directory = root / ITERATIONS_DIR
    if not os.path.lexists(directory):
        return None
    if not directory.is_dir():
        raise ProjectRecordError(directory, "the entry is not a directory")
    return directory


def _read_card(root: Path, iteration: str) -> IterationCard:
    """Read an accepted iteration's card; anything else is `UnknownIterationError`."""
    path = card_path(root, iteration)
    if _ITERATION_ID.fullmatch(iteration) is None or _iterations_dir(root) is None:
        raise UnknownIterationError(iteration)
    if not os.path.lexists(path):
        raise UnknownIterationError(iteration)
    try:
        card = IterationCard.model_validate_json(path.read_text())
    except (OSError, ValueError) as e:
        raise ProjectRecordError(path, str(e)) from e
    if card.id != iteration:
        raise ProjectRecordError(path, f"the card names '{card.id}', not '{iteration}'")
    return card


def _store_card(root: Path, card: IterationCard) -> None:
    path = card_path(root, card.id)
    path.parent.mkdir(exist_ok=True)
    write_atomic(path, card.model_dump_json(indent=2) + "\n")
    touch_watch(root)


def stop_lost_work(root: Path) -> None:
    """Mark every card and run still running as stopped; the caller holds the project lock.

    A finished card whose additional run was lost keeps its outcome. A running exploration is
    marked stopped from its stored search alone, so no read here can recover again.
    """
    from clo.core.explorations import save, searches

    now = datetime.now(UTC)
    for search in searches(root):
        if search.state == "running":
            phase = search.phase
            if search.tries:
                last = _read_card(root, search.tries[-1])
                if last.state == "running":
                    phase = last.phase
            baseline = search.baseline
            if baseline and baseline.state == "running":
                baseline = baseline.model_copy(update={"state": "stopped"})
            save(
                root,
                search.model_copy(
                    update={
                        "state": "stopped",
                        "ended_at": now,
                        "stop_reason": "Writer process ended",
                        "phase": phase,
                        "baseline": baseline,
                    }
                ),
            )
    for iteration in _accepted_ids(root):
        card = _read_card(root, iteration)
        runs = [
            run.model_copy(update={"state": "stopped"}) if run.state == "running" else run
            for run in card.runs
        ]
        if card.state == "running":
            _store_card(
                root, card.model_copy(update={"state": "stopped", "ended_at": now, "runs": runs})
            )
        elif runs != card.runs:
            _store_card(root, card.model_copy(update={"runs": runs}))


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


def record_artifact(folder: Path, iteration: str, candidate: Path, *, repair: bool = False) -> Path:
    """Record an independent copy of the whole candidate and its export; return the export path.

    The copy is staged, the export is made from the copy, both are renamed into place and the
    card names the artifact last, so a failure leaves the card without an artifact.
    """
    root = folder.resolve()
    card = _read_card(root, iteration)
    if card.artifact is not None and not (repair and card.state == "running"):
        raise ArtifactAlreadyRecordedError(iteration, card.artifact)
    source = candidate.resolve()
    if not source.is_file() and not source.is_dir():
        raise ArtifactCopyError(f"Candidate '{candidate}' is not an existing file or directory.")
    if overlaps_folder(source, root):
        raise ArtifactCopyError(
            f"Candidate '{candidate}' is, contains or lies inside the project folder '{root}'."
        )
    name = source.name
    if not is_plain_name(name):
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
    return restore_export(root, artifact, name)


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


def _usable(card: IterationCard) -> bool:
    """A recorded artifact that produced samples can be branched from and run again."""
    return card.artifact is not None and any(run.file_count for run in card.runs)


def create_branch(folder: Path, iteration: str, name: str) -> None:
    """Record a branch whose current is `iteration` and whose history is its source's through it.

    The source is the branch that owns the card. Its own cards up to the chosen one, failed
    edits included, follow whatever the source inherited; the caller holds `activity.writer`.
    """
    root = folder.resolve()
    record = load_record(root)
    card = _read_card(root, iteration)
    if not is_plain_name(name):
        raise InvalidBranchError("name", f"The name '{name}' is not a single path component.")
    if name in {b.name for b in record.branches}:
        raise InvalidBranchError("name", f"Branch '{name}' already exists.")
    if not _usable(card):
        raise InvalidBranchError(
            "iteration", f"Iteration '{iteration}' has no usable recorded artifact."
        )
    retired = set(record.discarded_iterations)
    if iteration in retired:
        carrier = next((b for b in record.branches if iteration in b.inherited), None)
        if carrier is None:
            raise UnknownIterationError(iteration)
        inherited = carrier.inherited[: carrier.inherited.index(iteration) + 1]
    else:
        owner = next((b for b in record.branches if b.name == card.branch), None)
        limit = int(iteration[1:])
        own = [
            i
            for i in reversed(_accepted_ids(root))
            if i not in retired
            and int(i[1:]) <= limit
            and _read_card(root, i).branch == card.branch
        ]
        inherited = (owner.inherited if owner else []) + own
    branch = BranchRecord.model_validate(
        {
            "name": name,
            "from": Origin(branch=card.branch, iteration=iteration),
            "current": iteration,
            "inherited": inherited,
        }
    )
    store_record(root, record.model_copy(update={"branches": [*record.branches, branch]}))


_EXPLORATION_ID = re.compile(r"e[1-9][0-9]*")


def _as_iteration(root: Path, card: IterationCard, running: Running | None) -> Iteration:
    """The caller `Iteration` of a card; a deleted export is restored so its path is present.

    Run output directories are stored relative to the project folder and read as absolute.
    """
    fields = {name: getattr(card, name) for name in IterationCard.model_fields}
    fields["runs"] = [
        run.model_copy(update={"output_dir": str(root / run.output_dir)}) for run in card.runs
    ]
    fields["artifact"] = (
        str(restore_export(root, card.id, card.artifact)) if card.artifact is not None else None
    )
    stoppable = running is not None and running.on == card.id and running.can_stop
    actions: list[Literal["branch", "integrate", "run", "stop"]] = []
    if stoppable:
        actions = ["stop"]
    elif running is None and _usable(card):
        actions = ["branch", "integrate", "run"]
    return Iteration(**fields, actions=actions)


def read_item(folder: Path, item: str) -> Iteration | Exploration:
    """Read an iteration or, for an exploration ID, the exploration with its tries."""
    from clo.core.explorations import read_exploration

    root = folder.resolve()
    if _EXPLORATION_ID.fullmatch(item):
        load_record(root)
        return read_exploration(root, item)
    return read_iteration(root, item)


def read_iteration(folder: Path, iteration: str) -> Iteration:
    """Read one card as the caller `Iteration`; a deleted export is restored, nothing else written.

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
    running = activity.current(root)
    return _as_iteration(root, _read_card(root, iteration), running)


def _accepted_ids(root: Path) -> list[str]:
    """The IDs of the card files present, newest first; temporary files do not match."""
    directory = _iterations_dir(root)
    if directory is None:
        return []
    try:
        found = [p.stem for p in directory.iterdir() if p.suffix == ".json"]
    except OSError as e:
        raise ProjectRecordError(directory, str(e)) from e
    return sorted((i for i in found if _ITERATION_ID.fullmatch(i)), key=lambda i: -int(i[1:]))


def read_history(folder: Path, branch: str, page: int = 1) -> History:
    """Read one page of a branch's history, newest first, in pages of `PAGE_SIZE`.

    The history is the branch's own cards and the cards it inherited, with each exploration
    standing for its tries; an inherited exploration shows only the tries that were inherited.
    """
    from clo.core.explorations import read_exploration, searches

    root = folder.resolve()
    record = load_record(root)
    entry = next((b for b in record.branches if b.name == branch), None)
    if entry is None:
        raise UnknownBranchError(branch)
    running = activity.current(root)
    inherited = set(entry.inherited)
    retired = set(record.discarded_iterations)
    discarded = set(record.discarded_explorations)
    found = searches(root)
    grouped = {t for s in found for t in s.tries}
    entries: list[tuple[datetime, int, IterationCard | str]] = [
        (card.started_at, int(card.id[1:]), card)
        for card in (_read_card(root, i) for i in _accepted_ids(root) if i not in grouped)
        if card.id in inherited or (card.branch == branch and card.id not in retired)
    ]
    entries += [
        (s.started_at, int(s.id[1:]), s.id)
        for s in found
        if (s.branch == branch and s.id not in discarded) or inherited.intersection(s.tries)
    ]
    entries.sort(key=lambda e: (e[0], e[1]), reverse=True)
    last = max(1, math.ceil(len(entries) / PAGE_SIZE))
    if page > last:
        raise PageOutOfRangeError(page, last)
    start = (page - 1) * PAGE_SIZE
    items: list[Iteration | Exploration] = []
    for _, _, item in entries[start : start + PAGE_SIZE]:
        if isinstance(item, IterationCard):
            items.append(_as_iteration(root, item, running))
            continue
        exploration = read_exploration(root, item)
        if exploration.branch != branch or item in discarded:
            exploration = exploration.model_copy(
                update={
                    "tries": [t for t in exploration.tries if t.id in inherited],
                    "choices": [],
                    "actions": [],
                }
            )
        items.append(exploration)
    return History(
        branch=branch, page=page, next_page=page + 1 if page < last else None, items=items
    )
