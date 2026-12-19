"""Starting a project never opens an existing Git repository (#217 rework of #216 revision 1).

A directory that is already a Git repository is refused whatever its refs, and its index, HEAD and
files are left as they were.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.directed_support import Scratch
from tests.test_project_start import Start, empty, git, scratch, start

__all__ = ["empty", "scratch", "start"]


@pytest.mark.parametrize("staged", [False, True], ids=["unstaged", "staged"])
def test_an_existing_repository_is_refused_with_index_head_and_files_unchanged(
    start: Start, empty: Path, scratch: Scratch, staged: bool
) -> None:
    git(empty, "init", "-b", "new")
    (empty / "local-note").write_text("unrelated work\n")
    if staged:
        git(empty, "add", "local-note")
    index = git(empty, "ls-files", "--stage")
    head = git(empty, "symbolic-ref", "HEAD")

    start().refusal()

    assert git(empty, "ls-files", "--stage") == index
    assert git(empty, "symbolic-ref", "HEAD") == head == "refs/heads/new"
    assert git(empty, "for-each-ref") == ""
    assert (empty / "local-note").read_text() == "unrelated work\n"
    assert not (empty / "clo").exists()
    assert scratch.ledger_entries() == []
