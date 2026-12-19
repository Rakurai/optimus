"""Unit tests for the permission scope derivation: rule strings and the symlink scan."""

from __future__ import annotations

from pathlib import Path

from clo.core.permission_scope import Link, scope_rules
from clo.models.manifest import SurfaceEntry

WT = Path("/work/tree")


def _dir_entry(path: str = "plugin/prompts") -> SurfaceEntry:
    return SurfaceEntry(id="prompts", kind="prompt", path=path, directory=True)


class TestWhatLinksDeny:
    def test_a_link_out_of_the_worktree_is_denied_for_read_and_edit(self) -> None:
        link = Link(path=Path("/work/tree/plugin/prompts/out"), target=Path("/elsewhere/secret"))
        rules = scope_rules(WT, [_dir_entry()], [link])
        assert rules.deny == [
            "Read(//work/tree/plugin/prompts/out)",
            "Read(//work/tree/plugin/prompts/out/**)",
            "Edit(//work/tree/plugin/prompts/out)",
            "Edit(//work/tree/plugin/prompts/out/**)",
        ]


