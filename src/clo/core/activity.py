"""One writer per project: the lock, the published activity, and the stop request.

The writer holds an advisory `flock` on `.lock` for as long as it runs, so the operating system
drops it when the process dies. `activity.json` names the writer's process and what it is doing;
`stop` is a marker the stop command leaves for work that cannot take a signal. Readers never take
the lock for long: they only test it, so every read stays available while work is active.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import signal
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel

from clo.core.project_store import NotAProjectError, touch_watch, write_atomic
from clo.models.caller import Running
from clo.models.project import RECORD_FILE

LOCK_FILE = ".lock"
ACTIVITY_FILE = "activity.json"
STOP_FILE = "stop"


class BusyError(Exception):
    """Another process is writing to this project."""

    def __init__(self, root: Path) -> None:
        super().__init__(f"Another operation is active on '{root}'.")


class Stopped(Exception):  # noqa: N818
    """The operator asked the active operation to stop."""

    def __init__(self) -> None:
        super().__init__("The operation was stopped.")


class _Activity(BaseModel):
    pid: int
    running: Running | None = None


def _try_lock(root: Path) -> int | None:
    """Take the project lock without waiting; None when another process holds it."""
    fd = os.open(root / LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


def _store(root: Path, activity: _Activity) -> None:
    write_atomic(root / ACTIVITY_FILE, activity.model_dump_json() + "\n")


def _clear(root: Path) -> None:
    (root / STOP_FILE).unlink(missing_ok=True)
    (root / ACTIVITY_FILE).unlink(missing_ok=True)


def _recover(root: Path) -> None:
    """Report work whose process is gone as stopped; the caller holds the lock."""
    from clo.core.iteration_store import stop_lost_work
    from clo.core.transcripts import recover_transcripts

    stop_lost_work(root)
    recover_transcripts(root)
    _clear(root)
    touch_watch(root)


@contextlib.contextmanager
def writer(root: Path) -> Iterator[None]:
    """Hold the project's only writer slot; `BusyError` when another process has it."""
    if not (root / RECORD_FILE).is_file():
        raise NotAProjectError(root)
    fd = _try_lock(root)
    if fd is None:
        raise BusyError(root)
    try:
        if (root / ACTIVITY_FILE).exists():
            _recover(root)
        (root / STOP_FILE).unlink(missing_ok=True)
        _store(root, _Activity(pid=os.getpid()))
        try:
            yield
        finally:
            _clear(root)
            touch_watch(root)
    finally:
        os.close(fd)


def publish(root: Path, running: Running) -> None:
    """Make the active work visible to readers; call it after the card is accepted."""
    _store(root, _Activity(pid=os.getpid(), running=running))
    touch_watch(root)


def check_stop(root: Path) -> None:
    """Raise `Stopped` once a stop was requested."""
    if (root / STOP_FILE).exists():
        raise Stopped


def current(root: Path) -> Running | None:
    """The active work, or None when idle.

    A writer that died leaves its activity behind with the lock free: the first inspection
    marks its work stopped and clears it. Does nothing to a project that has never been written.
    """
    if not (root / ACTIVITY_FILE).exists():
        return None
    fd = _try_lock(root)
    if fd is None:
        try:
            return _Activity.model_validate_json((root / ACTIVITY_FILE).read_text()).running
        except FileNotFoundError:
            return None
    try:
        if (root / ACTIVITY_FILE).exists():
            _recover(root)
    finally:
        os.close(fd)
    return None


def request_stop(root: Path) -> None:
    """Leave the stop marker and interrupt the active process; does nothing when idle."""
    if current(root) is None:
        return
    try:
        pid = _Activity.model_validate_json((root / ACTIVITY_FILE).read_text()).pid
    except FileNotFoundError:
        return
    (root / STOP_FILE).touch()
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGINT)
