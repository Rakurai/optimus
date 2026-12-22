"""The project's one writer and the record ``clo status`` reads (G3, O11).

The record never outlives its holder's process, and reading it never takes the lock.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from clo.core.active_operation import hold_project, read_active
from clo.core.project_lock import RunInProgressError


def _hold(root: Path, run_id: str = "run-1"):  # type: ignore[no-untyped-def]
    return hold_project(
        root, kind="run", run_id=run_id, branch="main", events_file=f"clo/output/{run_id}/events.jsonl"
    )


def test_a_held_project_reads_as_active_and_a_released_one_as_idle(tmp_path: Path) -> None:
    assert read_active(tmp_path) is None

    with _hold(tmp_path):
        active = read_active(tmp_path)
        assert active is not None
        assert (active.kind, active.run_id, active.branch, active.events_file) == (
            "run",
            "run-1",
            "main",
            "clo/output/run-1/events.jsonl",
        )

    assert read_active(tmp_path) is None


def test_a_second_holder_is_refused_with_the_first_holders_identity(tmp_path: Path) -> None:
    with _hold(tmp_path, "run-1"), pytest.raises(RunInProgressError) as refused:
        _hold(tmp_path, "run-2").__enter__()

    assert refused.value.active is not None
    assert refused.value.active.run_id == "run-1"


def test_a_holder_killed_without_cleanup_reads_as_idle_and_frees_the_project(
    tmp_path: Path,
) -> None:
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from clo.core.active_operation import hold_project
        with hold_project(Path(sys.argv[1]), kind="run", run_id="dead", branch=None, events_file="e"):
            os._exit(0)
        """
    )
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True)

    assert read_active(tmp_path) is None
    with _hold(tmp_path, "run-3"):
        assert read_active(tmp_path) is not None
