"""``--events`` must name a file ``clo`` can append to, and a failed event write is a warning (R5).

A path that cannot be appended to is refused before the project is held, so no run directory and no
event file appear. A write that fails after the batch is recorded keeps the result and the batch.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core import plugin_run
from tests.plugin_support import (
    RecordingPlugin,
    batch_files,
    clo,
    document,
    error,
    make_project,
    ref,
)


class Plugin(RecordingPlugin):
    pass


def _assert_refused(project: Path, failure: dict[str, object]) -> None:
    assert failure["code"] == "INVALID_REQUEST"
    assert failure["stage"] == "input"
    errors = failure["details"]["errors"]  # type: ignore[index]
    assert [(e["path"], e["code"]) for e in errors] == [("events", "FIELD_VALUE")]
    assert not (project / "clo" / "output").exists() or not any(
        (project / "clo" / "output").iterdir()
    )


def test_an_events_path_naming_a_directory_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    target = tmp_path / "events-dir"
    target.mkdir()

    _assert_refused(project, error(clo(project, "run", "--events", str(target)), 1))
    assert list(target.iterdir()) == []


def test_an_events_path_under_a_file_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    blocker = tmp_path / "blocker"
    blocker.write_text("x")

    _assert_refused(project, error(clo(project, "run", "--events", str(blocker / "e.jsonl")), 1))


def test_an_events_path_in_an_unwritable_directory_is_refused(tmp_path: Path) -> None:
    import os

    if os.geteuid() == 0:
        pytest.skip("needs a file permission to be enforced")
    project = make_project(tmp_path, ref(Plugin))
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        _assert_refused(project, error(clo(project, "run", "--events", str(locked / "e.jsonl")), 1))
        assert list(locked.iterdir()) == []
    finally:
        locked.chmod(0o700)


def test_a_failed_terminal_event_write_is_a_warning_and_keeps_the_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path, ref(Plugin))

    def fail(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(plugin_run, "_write_terminal", fail)
    result = document(clo(project, "run"))

    assert "infrastructure: could not write the event file" in result["warnings"]
    assert len(batch_files(project)) == 1
