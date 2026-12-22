from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clo.core.active_operation import ActiveOperation


class RunInProgressError(Exception):
    """Another command holds this project's lock."""

    code = "RUN_IN_PROGRESS"

    def __init__(self, message: str, active: ActiveOperation | None = None) -> None:
        super().__init__(message)
        self.active = active

    @property
    def message(self) -> str:
        return str(self)


@contextmanager
def project_lock(root: Path) -> Iterator[None]:
    """Hold the project's lock; the OS drops it when the process dies."""
    lock_dir = root / ".clo-worktrees"
    lock_dir.mkdir(exist_ok=True)
    with (lock_dir / "run.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunInProgressError("Another clo command holds this project's lock.") from None
        yield
