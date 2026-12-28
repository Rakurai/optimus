"""Two concurrent `start` calls into one destination never destroy a completed project: exactly one
completes, the other is refused as a non-empty destination, and the loser removes nothing the
winner made (slice 402, R3)."""

from __future__ import annotations

import contextlib
import threading
import time
from pathlib import Path

import pytest

from clo.core import project_store
from clo.core.plugin_discovery import describe_plugin
from clo.models.plugin import DomainDescription
from tests.plugin_support import PLUGIN_ID, install_plugin


def _tree(root: Path) -> dict[str, bytes | None]:
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in sorted(root.rglob("*"))
    }


@pytest.fixture
def description(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DomainDescription:
    install_plugin(tmp_path / "site", monkeypatch, artifact="program", import_paths=None)
    return describe_plugin(PLUGIN_ID)


@pytest.fixture
def original(tmp_path: Path) -> Path:
    program = tmp_path / "original" / "program"
    (program / "src").mkdir(parents=True)
    (program / "main.py").write_text("print('main')\n")
    (program / "src" / "extra.py").write_text("print('extra')\n")
    return program


@pytest.mark.parametrize("pre_existing_empty", [False, True], ids=["created", "pre-existing-empty"])
def test_two_concurrent_starts_leave_exactly_one_complete_readable_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    description: DomainDescription,
    original: Path,
    pre_existing_empty: bool,
) -> None:
    reference = tmp_path / "reference"
    project_store.create_project(reference, "poster", description, original)
    expected = _tree(reference)

    folder = tmp_path / "contested"
    if pre_existing_empty:
        folder.mkdir()
    meet = threading.Barrier(2)
    real_overlaps = project_store.overlaps_folder
    real_copy = project_store.copy_source

    def overlaps_after_both_have_looked(source: Path, target: Path) -> bool:
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait(timeout=1)
        return real_overlaps(source, target)

    def slow_copy(source: Path, destination: Path, entries: list[str] | None) -> None:
        time.sleep(0.1)
        real_copy(source, destination, entries)

    monkeypatch.setattr(project_store, "overlaps_folder", overlaps_after_both_have_looked)
    monkeypatch.setattr(project_store, "copy_source", slow_copy)

    outcomes: list[BaseException | None] = []

    def attempt() -> None:
        try:
            project_store.create_project(folder, "poster", description, original)
            outcomes.append(None)
        except BaseException as e:
            outcomes.append(e)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    refusals = [o for o in outcomes if o is not None]
    assert len(outcomes) == len(threads) and len(refusals) == 1
    assert isinstance(refusals[0], project_store.DestinationNotEmptyError)
    assert _tree(folder) == expected
    assert project_store.read_project(folder).project == "poster"
