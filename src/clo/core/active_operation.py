"""The project's one writer and the record ``clo status`` reads (G3, O11).

``hold_project`` takes the project lock and publishes who holds it in
``.clo-worktrees/active.json``. A record counts only while its process is alive, so a holder
killed without cleanup reads as idle, and reading never takes the lock.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from clo.core.project_lock import RunInProgressError, project_lock

_RECORD = "active.json"


@dataclass(frozen=True)
class ActiveOperation:
    """The operation that holds a project."""

    kind: str
    run_id: str
    branch: str | None
    events_file: str
    at: str | None = None
    pinned_revision: str | None = None


def _record_path(root: Path) -> Path:
    return root / ".clo-worktrees" / _RECORD


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_active(root: Path) -> ActiveOperation | None:
    """The operation holding the project, or ``None`` when no live process holds it."""
    try:
        data = json.loads(_record_path(root).read_text())
        if not _alive(int(data["pid"])):
            return None
        return ActiveOperation(
            kind=str(data["kind"]),
            run_id=str(data["run_id"]),
            branch=None if data.get("branch") is None else str(data["branch"]),
            events_file=str(data["events_file"]),
            at=None if data.get("at") is None else str(data["at"]),
            pinned_revision=(
                None if data.get("pinned_revision") is None else str(data["pinned_revision"])
            ),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


@contextmanager
def hold_project(
    root: Path,
    *,
    kind: str,
    run_id: str,
    branch: str | None,
    events_file: str,
    at: str | None = None,
    pinned_revision: str | None = None,
) -> Iterator[None]:
    """Hold the project's lock and record the holder until exit, removing the record last."""
    try:
        with project_lock(root):
            record = _record_path(root)
            pending = record.with_suffix(".tmp")
            fields = {
                "kind": kind,
                "run_id": run_id,
                "branch": branch,
                "at": at,
                "pinned_revision": pinned_revision,
                "events_file": events_file,
                "pid": os.getpid(),
            }
            pending.write_text(
                json.dumps({key: value for key, value in fields.items() if value is not None})
            )
            pending.replace(record)
            try:
                yield
            finally:
                record.unlink(missing_ok=True)
    except RunInProgressError as refused:
        if refused.active is None:
            refused.active = read_active(root)
        raise
