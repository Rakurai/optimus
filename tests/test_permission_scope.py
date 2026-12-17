"""Unit tests for the permission scope derivation: rule strings and the symlink scan."""

from __future__ import annotations

from pathlib import Path

from clo.core.permission_scope import Link, find_links, scope_rules
from clo.models.manifest import SurfaceEntry

WT = Path("/work/tree")


def _dir_entry(path: str = "plugin/prompts") -> SurfaceEntry:
    return SurfaceEntry(id="prompts", kind="prompt", path=path, directory=True)


def _file_entry(path: str = "plugin/config.yaml") -> SurfaceEntry:
    return SurfaceEntry(id="config", kind="config", path=path)


READ_ALLOW = [
    "Read(//work/tree/**)",
    "Glob(//work/tree/**)",
    "Grep(//work/tree/**)",
]


class TestWhatTheWorktreeAllows:
    def test_a_directory_entry_is_writable_below_it(self) -> None:
        rules = scope_rules(WT, [_dir_entry()], [])
        assert rules.allow == [*READ_ALLOW, "Edit(//work/tree/plugin/prompts/**)"]
        assert rules.deny == []

    def test_a_trailing_slash_on_a_directory_entry_is_not_doubled(self) -> None:
        rules = scope_rules(WT, [_dir_entry("plugin/prompts/")], [])
        assert "Edit(//work/tree/plugin/prompts/**)" in rules.allow

    def test_a_file_entry_is_writable_at_its_exact_path_only(self) -> None:
        rules = scope_rules(WT, [_file_entry()], [])
        assert rules.allow == [*READ_ALLOW, "Edit(//work/tree/plugin/config.yaml)"]
        assert "Edit(//work/tree/plugin/config.yaml.bak)" not in rules.allow
        assert not any(r.startswith("Edit(//work/tree/plugin/config.yaml/") for r in rules.allow)

    def test_an_empty_surface_leaves_nothing_writable(self) -> None:
        rules = scope_rules(WT, [], [])
        assert rules.allow == READ_ALLOW
        assert not any(r.startswith("Edit") for r in rules.allow)

    def test_each_entry_gets_its_own_edit_rule_in_order(self) -> None:
        rules = scope_rules(WT, [_dir_entry(), _file_entry()], [])
        assert rules.allow[3:] == [
            "Edit(//work/tree/plugin/prompts/**)",
            "Edit(//work/tree/plugin/config.yaml)",
        ]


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

    def test_a_link_to_a_non_surface_directory_in_the_worktree_denies_edit_only(self) -> None:
        link = Link(path=Path("/work/tree/plugin/prompts/up"), target=Path("/work/tree/clo"))
        rules = scope_rules(WT, [_dir_entry()], [link])
        assert rules.deny == [
            "Edit(//work/tree/plugin/prompts/up)",
            "Edit(//work/tree/plugin/prompts/up/**)",
        ]

    def test_a_link_to_a_surface_path_has_no_deny(self) -> None:
        link = Link(
            path=Path("/work/tree/plugin/prompts/alias"),
            target=Path("/work/tree/plugin/prompts/real"),
        )
        rules = scope_rules(WT, [_dir_entry()], [link])
        assert rules.deny == []

    def test_a_link_to_a_file_entry_has_no_deny_and_one_to_its_sibling_does(self) -> None:
        ok = Link(path=Path("/work/tree/a"), target=Path("/work/tree/plugin/config.yaml"))
        bak = Link(path=Path("/work/tree/b"), target=Path("/work/tree/plugin/config.yaml.bak"))
        rules = scope_rules(WT, [_file_entry()], [ok, bak])
        assert rules.deny == ["Edit(//work/tree/b)", "Edit(//work/tree/b/**)"]

    def test_with_an_empty_surface_every_link_is_edit_denied(self) -> None:
        link = Link(path=Path("/work/tree/l"), target=Path("/work/tree/x"))
        rules = scope_rules(WT, [], [link])
        assert rules.deny == ["Edit(//work/tree/l)", "Edit(//work/tree/l/**)"]


class TestFindLinks:
    def test_lists_symlinks_with_resolved_targets_and_skips_git(self, tmp_path: Path) -> None:
        wt = tmp_path / "wt"
        outside = tmp_path / "outside"
        outside.mkdir()
        (wt / "plugin" / "prompts").mkdir(parents=True)
        (wt / "plugin" / "real.txt").write_text("x")
        (wt / ".git").mkdir()
        (wt / ".git" / "gitlink").symlink_to(outside)
        (wt / "plugin" / "out").symlink_to(outside)
        (wt / "plugin" / "prompts" / "alias").symlink_to(wt / "plugin" / "real.txt")
        (wt / "dirlink").symlink_to(wt / "plugin")

        real_wt = wt.resolve()
        found = {link.path: link.target for link in find_links(wt)}

        assert found == {
            real_wt / "plugin" / "out": outside.resolve(),
            real_wt / "plugin" / "prompts" / "alias": real_wt / "plugin" / "real.txt",
            real_wt / "dirlink": real_wt / "plugin",
        }

    def test_a_tree_without_links_has_none(self, tmp_path: Path) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "f").write_text("x")
        assert find_links(tmp_path) == []

    def test_a_link_inside_a_linked_directory_is_not_followed(self, tmp_path: Path) -> None:
        wt = tmp_path / "wt"
        wt.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "inner").symlink_to(tmp_path)
        (wt / "out").symlink_to(outside)
        assert [link.path for link in find_links(wt)] == [wt.resolve() / "out"]
