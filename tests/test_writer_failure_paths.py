"""A failed atomic write leaves the previous record readable."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from clo.core import project_store


def _files(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def test_a_failed_atomic_write_keeps_the_old_file_and_removes_the_temporary_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "record.json"
    target.write_text("old")

    def refuse(_src: object, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)

    with pytest.raises(project_store.RecordWriteError, match="disk full"):
        project_store.write_atomic(target, "new")

    assert target.read_text() == "old"
    assert _files(tmp_path) == {"record.json"}
