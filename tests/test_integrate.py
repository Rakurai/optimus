"""``clo integrate`` squashes an approved branch into a target and deletes the branch."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from clo.cli.app import app
from tests.git_helpers import commit_tree_to_branch
from tests.git_record_support import Plugin, git, seed_plugin, steps
from tests.scripted_run import optimize_cli, scripted_run, stderr_error

runner = CliRunner(mix_stderr=False)


def integrate(plugin: Plugin, branch: str = "try/x", into: str = "main") -> Result:
    return runner.invoke(
        app,
        ["integrate", "--branch", branch, "--into", into, "--message", "Use fewer steps\nbecause",
         "-d", str(plugin.repo), "-o", "json"],
    )  # fmt: skip


def refs(plugin: Plugin) -> str:
    return git("for-each-ref", "--format=%(refname) %(objectname)", cwd=plugin.repo)


def plain_commit(plugin: Plugin, branch: str, *, parent: str) -> str:
    """A commit on ``branch`` that is no card, with the parent's tree."""
    tree = git("rev-parse", f"{parent}^{{tree}}", cwd=plugin.repo)
    return commit_tree_to_branch(
        tree=tree, message="manual", branch=branch, parent=parent, cwd=plugin.repo
    )


def refused(plugin: Plugin, code: str, **names: str) -> None:
    before = refs(plugin)
    done = integrate(plugin, **names)
    assert done.exit_code == 1
    assert stderr_error(done)["code"] == code
    assert refs(plugin) == before


def test_a_rendered_branch_becomes_one_card_on_the_target_and_is_deleted(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path)
    git("branch", "try/x", "main", cwd=plugin.repo)
    start = git("rev-parse", "main", cwd=plugin.repo)
    with scripted_run(plugin, {"exp-001": [steps(7)]}):
        assert optimize_cli(plugin, "--branch", "try/x", "--instruction", "fewer").exit_code == 0
    card = git("rev-parse", "try/x", cwd=plugin.repo)

    done = integrate(plugin)

    assert done.exit_code == 0, done.stderr
    result = json.loads(done.stdout)
    sha = git("rev-parse", "main", cwd=plugin.repo)
    assert result["commit_sha"] == sha
    assert (result["into"], result["deleted_branch"]) == ("main", "try/x")
    assert git("show", "-s", "--format=%P", sha, cwd=plugin.repo) == start
    assert git("rev-parse", f"{sha}^{{tree}}", cwd=plugin.repo) == git(
        "rev-parse", f"{card}^{{tree}}", cwd=plugin.repo
    )
    assert git("log", "-1", "--format=%s", cwd=plugin.repo) == "clo-integrate: Use fewer steps"
    message = git("log", "-1", "--format=%B", cwd=plugin.repo)
    assert "Hypothesis:\nUse fewer steps\nbecause" in message
    assert "CLO-Goal" not in message
    assert f"CLO-Output-Dir: {result['output_subpath']}" in message
    assert git("branch", "--list", "try/x", cwd=plugin.repo) == ""
    shown = runner.invoke(app, ["show", sha, "-d", str(plugin.repo), "-o", "json"])
    assert shown.exit_code == 0 and json.loads(shown.stdout)["metrics_after"]["score"] == 0.875
    assert (plugin.repo / "surfaces" / "sampler.yaml").read_text().startswith("steps: 7")


def test_a_missing_branch_or_one_that_adds_nothing_is_refused(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path)
    git("branch", "try/x", "main", cwd=plugin.repo)

    refused(plugin, "BRANCH_NOT_FOUND", branch="nope")
    refused(plugin, "NOTHING_TO_INTEGRATE")
    refused(plugin, "NOTHING_TO_INTEGRATE", branch="main")


def test_a_target_that_moved_is_refused(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path)
    main = git("rev-parse", "main", cwd=plugin.repo)
    git("branch", "try/x", main, cwd=plugin.repo)
    plain_commit(plugin, "try/x", parent=main)
    git("commit", "--allow-empty", "-m", "moved", cwd=plugin.repo)

    refused(plugin, "TARGET_MOVED")


def test_a_dirty_target_or_a_checked_out_branch_is_refused(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path)
    main = git("rev-parse", "main", cwd=plugin.repo)
    git("branch", "try/x", main, cwd=plugin.repo)
    plain_commit(plugin, "try/x", parent=main)
    git("worktree", "add", str(tmp_path / "other"), "try/x", cwd=plugin.repo)
    refused(plugin, "BRANCH_IN_USE")
    git("worktree", "remove", "--force", str(tmp_path / "other"), cwd=plugin.repo)

    (plugin.repo / "plugin" / "run.py").write_text("print('edited')\n")
    refused(plugin, "DIRTY_CHECKOUT")


def test_a_branch_whose_result_was_never_rendered_is_refused(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path)
    main = git("rev-parse", "main", cwd=plugin.repo)
    git("branch", "try/x", main, cwd=plugin.repo)
    plain_commit(plugin, "try/x", parent=main)

    refused(plugin, "NOT_RENDERED")


def test_a_hand_edit_after_the_last_result_is_refused(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path)
    git("branch", "try/x", "main", cwd=plugin.repo)
    with scripted_run(plugin, {"exp-001": [steps(7)]}):
        assert optimize_cli(plugin, "--branch", "try/x", "--instruction", "fewer").exit_code == 0
    card = git("rev-parse", "try/x", cwd=plugin.repo)
    commit_tree_to_branch(
        tree=git("rev-parse", "main^{tree}", cwd=plugin.repo),
        message="hand edit", branch="try/x", parent=card, cwd=plugin.repo,
    )  # fmt: skip

    refused(plugin, "NOT_RENDERED")
