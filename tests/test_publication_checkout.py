"""Regression cases for publication's checkout protection beyond the designed proofs: acceptance
outside the typed modes, Main held by a linked worktree, and ignored files under ignored
directories."""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.publication import PublicationError, preflight, publish
from tests.publication_support import Project, git, make_project, retain_execution


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return make_project(tmp_path / "project")


def _publish(project: Project, name: str, changes: dict[str, str | None], acceptance: str) -> str:
    execution = retain_execution(project, name, base=project.main(), changes=changes)
    return publish(
        project.root,
        iteration_id=execution.iteration_id,
        attempt_id=execution.attempt_id,
        expected_main=execution.base,
        acceptance=acceptance,
    ).commit


@pytest.mark.parametrize("acceptance", ["decline", "", "First"])
def test_acceptance_outside_the_typed_modes_is_refused_before_anything_moves(
    project: Project, acceptance: str
) -> None:
    execution = retain_execution(
        project, "bad-mode", base=project.main(), changes={"app.txt": "app v1\n"}
    )
    refs = project.refs()

    with pytest.raises(PublicationError) as at_start:
        preflight(project.root, base=project.main(), tree=execution.tree, acceptance=acceptance)
    with pytest.raises(PublicationError) as at_publish:
        publish(
            project.root,
            iteration_id=execution.iteration_id,
            attempt_id=execution.attempt_id,
            expected_main=execution.base,
            acceptance=acceptance,
        )

    assert (at_start.value.code, at_publish.value.code) == ("INVALID_ACCEPTANCE",) * 2
    assert project.refs() == refs


def test_main_held_by_a_linked_worktree_blocks_publication(project: Project, tmp_path: Path) -> None:
    git(project.root, "checkout", "-q", "-b", "work")
    linked = tmp_path / "linked"
    git(project.root, "worktree", "add", "-q", str(linked), "main")
    execution = retain_execution(
        project, "linked", base=project.main(), changes={"app.txt": "app v1\n"}
    )
    refs = project.refs()

    with pytest.raises(PublicationError) as refused:
        preflight(project.root, base=project.main(), tree=execution.tree, acceptance="first")

    assert refused.value.code == "CHECKOUT_CONFLICT"
    with pytest.raises(PublicationError) as at_publish:
        publish(
            project.root,
            iteration_id=execution.iteration_id,
            attempt_id=execution.attempt_id,
            expected_main=execution.base,
            acceptance="first",
        )
    assert at_publish.value.code == "CHECKOUT_CONFLICT"
    assert project.refs() == refs


def test_an_ignored_file_under_an_ignored_directory_blocks_publication(project: Project) -> None:
    (project.root / ".gitignore").write_text("*.log\nout/\n")
    git(project.root, "add", ".gitignore")
    git(project.root, "commit", "-q", "-m", "Ignore out")
    (project.root / "out").mkdir()
    (project.root / "out" / "mine.bin").write_text("my build output\n")
    execution = retain_execution(
        project, "into-out", base=project.main(), changes={"out/mine.bin": "theirs\n"}
    )
    before = (project.refs(), project.status())

    with pytest.raises(PublicationError) as refused:
        preflight(project.root, base=project.main(), tree=execution.tree, acceptance="first")

    assert refused.value.code == "CHECKOUT_CONFLICT"
    assert "out/mine.bin" in refused.value.message
    assert (project.refs(), project.status()) == before


def test_an_unrelated_ignored_file_in_the_same_directory_does_not_block(project: Project) -> None:
    (project.root / ".gitignore").write_text("*.log\nout/\n")
    git(project.root, "add", ".gitignore")
    git(project.root, "commit", "-q", "-m", "Ignore out")
    (project.root / "out").mkdir()
    (project.root / "out" / "other.bin").write_text("unrelated\n")

    published = _publish(project, "beside-out", {"out/new.bin": "new\n"}, "first")

    assert project.main() == published
    assert (project.root / "out" / "other.bin").read_text() == "unrelated\n"
    assert (project.root / "out" / "new.bin").read_text() == "new\n"


def _ignore(project: Project, *patterns: str) -> None:
    (project.root / ".gitignore").write_text("".join(f"{p}\n" for p in patterns))
    git(project.root, "add", ".gitignore")
    git(project.root, "commit", "-q", "--allow-empty", "-m", "Ignore local files")


def _assert_refused_untouched(project: Project, changes: dict[str, str | None]) -> None:
    execution = retain_execution(project, "obstructed", base=project.main(), changes=changes)
    before = (project.refs(), project.status())

    with pytest.raises(PublicationError) as at_start:
        preflight(project.root, base=project.main(), tree=execution.tree, acceptance="first")
    with pytest.raises(PublicationError) as at_publish:
        publish(
            project.root,
            iteration_id=execution.iteration_id,
            attempt_id=execution.attempt_id,
            expected_main=execution.base,
            acceptance="first",
        )

    assert (at_start.value.code, at_publish.value.code) == ("CHECKOUT_CONFLICT",) * 2
    assert (project.refs(), project.status()) == before


def test_an_ignored_file_where_the_result_needs_a_directory_blocks_publication(
    project: Project,
) -> None:
    _ignore(project, "*.log")
    (project.root / "notes.log").write_text("my notes\n")

    _assert_refused_untouched(project, {"notes.log/a.yaml": "a: 1\n"})

    assert (project.root / "notes.log").read_text() == "my notes\n"


def test_an_untracked_file_where_the_result_needs_a_directory_blocks_publication(
    project: Project,
) -> None:
    (project.root / "surfaces").write_text("mine\n")

    _assert_refused_untouched(project, {"surfaces/a.yaml": "a: 1\n"})

    assert (project.root / "surfaces").read_text() == "mine\n"


def test_an_ignored_symlink_ancestor_blocks_publication(project: Project, tmp_path: Path) -> None:
    _ignore(project, "link")
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep\n")
    (project.root / "link").symlink_to(target, target_is_directory=True)

    _assert_refused_untouched(project, {"link/a.yaml": "a: 1\n"})

    assert (project.root / "link").is_symlink()
    assert sorted(p.name for p in target.iterdir()) == ["keep.txt"]


def test_ignored_directory_content_blocks_a_result_that_puts_a_file_there(
    project: Project,
) -> None:
    _ignore(project, "out/")
    (project.root / "out").mkdir()
    (project.root / "out" / "mine.bin").write_text("my build output\n")

    _assert_refused_untouched(project, {"out": "a file\n"})

    assert (project.root / "out" / "mine.bin").read_text() == "my build output\n"


def test_a_local_edit_to_a_file_whose_only_change_is_its_mode_blocks_publication(
    project: Project,
) -> None:
    index = {"GIT_INDEX_FILE": str(project.root / ".git" / "mode-index")}
    git(project.root, "read-tree", project.main(), env=index)
    blob = git(project.root, "rev-parse", f"{project.main()}:app.txt")
    git(project.root, "update-index", "--cacheinfo", f"100755,{blob},app.txt", env=index)
    tree = git(project.root, "write-tree", env=index)
    preflight(project.root, base=project.main(), tree=tree, acceptance="first")
    (project.root / "app.txt").write_text("my edit\n")
    before = (project.refs(), project.status())

    with pytest.raises(PublicationError) as refused:
        preflight(project.root, base=project.main(), tree=tree, acceptance="first")

    assert refused.value.code == "CHECKOUT_CONFLICT"
    assert "app.txt" in refused.value.message
    assert (project.refs(), project.status()) == before
    assert (project.root / "app.txt").read_text() == "my edit\n"
