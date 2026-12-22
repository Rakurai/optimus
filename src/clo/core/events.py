"""The event file of one operation: appended lines a caller can follow (C3).

A writer numbers its lines from 1, stamps each with the time it was written, flushes every line
and never rewrites or truncates the file. The file and its parent directories appear with the first
line.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue

from clo.models.caller import EventKind, EventLine, OperationName

_IDENTITIES = (
    "optimization_id",
    "try_id",
    "execution_id",
    "attempt_id",
    "sample_id",
    "output_id",
)


def event_time() -> str:
    """The current time as RFC 3339 in UTC with a ``Z`` suffix."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class EventWriter:
    """Appends the event lines of one operation to ``path``."""

    def __init__(self, path: Path, *, run_id: str, operation: OperationName) -> None:
        self._path = path
        self._run_id = run_id
        self._operation: OperationName = operation
        self._sequence = 0

    @property
    def started(self) -> bool:
        """Whether any line has been written."""
        return self._sequence > 0

    def write(
        self, kind: EventKind, payload: dict[str, JsonValue], **identities: str | None
    ) -> None:
        """Append one line of ``kind`` carrying ``payload`` and the given identities."""
        unknown = set(identities) - set(_IDENTITIES)
        if unknown:
            raise ValueError(f"unknown event identity: {', '.join(sorted(unknown))}")
        line = EventLine(
            kind=kind,
            run_id=self._run_id,
            sequence=self._sequence + 1,
            time=event_time(),
            operation=self._operation,
            payload=payload,
            **identities,
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as stream:
            stream.write(line.model_dump_json(exclude_none=True) + "\n")
            stream.flush()
        self._sequence += 1
