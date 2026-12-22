"""A killed ``clo run`` leaves no read-only worktree that stops later commands (R4, N1, G3).

A run makes its worktree read-only, directories included, and restores that only on its way out.
A kill leaves a registered tree that Git cannot force-remove. The state is built here the way the
kill leaves it: a worktree Git has registered under ``.clo-worktrees`` with every path read-only.
Removing an orphan restores write permission first, and ``clo run`` clears the orphans of its own
kind under the project lock before it starts. A worktree of another kind is not its to remove.
"""

from __future__ import annotations

import os
import stat
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.git_record_support import seed_plugin, steps
from tests.plugin_support import RecordingPlugin, clo, document, make_project, ref
from tests.scripted_run import optimize_api, scripted_run

ORPHAN = "wt-run-20200101-000000-abcdef"


class Plugin(RecordingPlugin):
    pass


def _git(project: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=project, check=True, capture_output=True, text=True
    ).stdout


def _registered(project: Path) -> list[str]:
    listing = _git(project, "worktree", "list", "--porcelain")
    return [
        Path(line.removeprefix("worktree ")).name
        for line in listing.splitlines()
        if line.startswith("worktree ")
    ]


def _set_read_only(tree: Path, *, read_only: bool) -> None:
    paths = [tree]
    for directory, directories, files in os.walk(tree):
        paths.extend(Path(directory, entry) for entry in (*directories, *files))
    for path in reversed(paths) if read_only else paths:
        if path.is_symlink():
            continue
        mode = path.stat().st_mode
        path.chmod(mode & ~0o222 if read_only else mode | stat.S_IWUSR)


@pytest.fixture
def read_only_orphans() -> Iterator[list[Path]]:
    """Read-only trees a test registers; made writable again so the temporary directory clears."""
    trees: list[Path] = []
    yield trees
    for tree in trees:
        if tree.exists():
            _set_read_only(tree, read_only=False)


def _orphan(project: Path, name: str, trees: list[Path], *, read_only: bool = True) -> Path:
    tree = project / ".clo-worktrees" / name
    tree.parent.mkdir(exist_ok=True)
    _git(project, "worktree", "add", "--detach", str(tree), "HEAD")
    trees.append(tree)
    if read_only:
        _set_read_only(tree, read_only=True)
    return tree


def test_clo_run_removes_a_read_only_orphan_of_its_own_kind(
    tmp_path: Path, read_only_orphans: list[Path]
) -> None:
    project = make_project(tmp_path, ref(Plugin))
    orphan = _orphan(project, ORPHAN, read_only_orphans)

    document(clo(project, "run"))

    assert not orphan.exists()
    assert ORPHAN not in _registered(project)


def test_clo_run_leaves_a_worktree_of_another_kind_and_a_look_alike_alone(
    tmp_path: Path, read_only_orphans: list[Path]
) -> None:
    project = make_project(tmp_path, ref(Plugin))
    optimizer_tree = _orphan(
        project, "wt-20200101T000000-exp-001", read_only_orphans, read_only=False
    )
    lookalike = project / ".clo-worktrees" / "wt-run-20200102-000000-fedcba"
    lookalike.mkdir()
    (lookalike / "keep.txt").write_text("mine")

    document(clo(project, "run"))

    assert optimizer_tree.exists()
    assert "wt-20200101T000000-exp-001" in _registered(project)
    assert (lookalike / "keep.txt").read_text() == "mine"


def test_clo_optimize_starts_past_a_read_only_orphan_a_killed_run_left(
    tmp_path: Path, read_only_orphans: list[Path]
) -> None:
    plugin = seed_plugin(tmp_path / "p")
    _git(plugin.repo, "branch", "try/feature", "main")
    orphan = _orphan(plugin.repo, ORPHAN, read_only_orphans)

    with scripted_run(plugin, {"exp-001": [steps(7)]}):
        optimize_api(plugin, "feature", instruction="x")

    assert not orphan.exists()
    assert ORPHAN not in _registered(plugin.repo)
