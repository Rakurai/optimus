"""Unit tests for the permission scope derivation: rule strings and the symlink scan.

The rules only decide edits. Reads, globs and searches are allowed everywhere and no link is
denied for reading. What the CLI does with these strings is covered by
``test_conversation_scope.py``.
"""

from __future__ import annotations

from pathlib import Path

from clo.core.permission_scope import Link, find_links, scope_rules
from clo.models.manifest import SurfaceEntry

WT = Path("/work/tree")


def _dir_entry(path: str = "plugin/prompts") -> SurfaceEntry:
    return SurfaceEntry(id="prompts", kind="prompt", path=path, directory=True)


class TestReadsAreNotScoped:
    def test_read_glob_and_grep_are_allowed_without_a_path(self) -> None:
        rules = scope_rules(WT, [_dir_entry()], [])

        assert {"Read", "Glob", "Grep"} <= set(rules.allow)

    def test_no_link_produces_a_read_deny(self) -> None:
        out = Link(path=Path("/work/tree/plugin/prompts/out"), target=Path("/elsewhere/secret"))
        inside = Link(path=Path("/work/tree/plugin/prompts/in"), target=Path("/work/tree/plugin/x"))
        rules = scope_rules(WT, [_dir_entry()], [out, inside])

        assert not [r for r in rules.deny if r.startswith(("Read", "Glob", "Grep"))]


class TestWhatLinksDeny:
    def test_a_link_out_of_the_worktree_is_denied_for_edit_only(self) -> None:
        link = Link(path=Path("/work/tree/plugin/prompts/out"), target=Path("/elsewhere/secret"))
        rules = scope_rules(WT, [_dir_entry()], [link])
        assert rules.deny == [
            "Edit(//work/tree/plugin/prompts/out)",
            "Edit(//work/tree/plugin/prompts/out/**)",
        ]

    def test_a_link_in_the_worktree_but_out_of_the_surface_is_denied_for_edit(self) -> None:
        link = Link(path=Path("/work/tree/plugin/prompts/up"), target=Path("/work/tree/plugin/x"))
        rules = scope_rules(WT, [_dir_entry()], [link])
        assert rules.deny == [
            "Edit(//work/tree/plugin/prompts/up)",
            "Edit(//work/tree/plugin/prompts/up/**)",
        ]

    def test_a_link_that_stays_in_the_surface_is_not_denied(self) -> None:
        link = Link(
            path=Path("/work/tree/plugin/prompts/a"), target=Path("/work/tree/plugin/prompts/b")
        )
        assert scope_rules(WT, [_dir_entry()], [link]).deny == []

    def test_edits_to_the_surface_stay_allowed(self) -> None:
        assert "Edit(//work/tree/plugin/prompts/**)" in scope_rules(WT, [_dir_entry()], []).allow


class TestTheScanFeedsTheEditDenies:
    def test_a_real_link_out_of_the_worktree_yields_edit_denies_and_no_read_deny(
        self, tmp_path: Path
    ) -> None:
        worktree = tmp_path / "wt"
        (worktree / "plugin" / "prompts").mkdir(parents=True)
        secret = tmp_path / "secret.txt"
        secret.write_text("held\n")
        (worktree / "plugin" / "prompts" / "out").symlink_to(secret)
        root = worktree.resolve()

        rules = scope_rules(root, [_dir_entry()], find_links(root))

        link = root / "plugin" / "prompts" / "out"
        assert rules.deny == [f"Edit(/{link})", f"Edit(/{link}/**)"]
