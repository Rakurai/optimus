"""A change or experiment commits its tries on a named branch (end to end, scripted gateway)."""

from __future__ import annotations

import fcntl
import json
import subprocess
import sys
from pathlib import Path

from clo.core.run_loop import RunResult
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    SEVEN_STEPS_SCORE,
    both,
    delete,
    branch_commits,
    commit_message,
    file_at,
    git,
    seed_plugin,
    steps,
    tree_files,
    write,
)
from tests.platform_support import DECLARED_SECRET, seed_recording_plugin
from tests.scripted_run import (
    optimize_api,
    optimize_cli,
    scripted_run,
    stderr_error,
)

STRAY = write("plugin/stray.txt", "outside the surface\n")


def _tip(plugin_repo: Path, branch: str) -> str:
    return git("rev-parse", branch, cwd=plugin_repo)


def _output_files(repo: Path) -> list[Path]:
    out = repo / "clo" / "output"
    return [p for p in out.rglob("*") if p.is_file() and p.name != "audit.jsonl"] if out.exists() else []


def _output_entries(repo: Path) -> list[Path]:
    out = repo / "clo" / "output"
    return list(out.iterdir()) if out.exists() else []


def _make_branch(repo: Path, name: str) -> None:
    git("branch", name, "main", cwd=repo)


class TestAChange:
    def test_commits_one_child_of_the_tip_on_a_branch_that_is_not_checked_out(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        tip = _tip(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            result = optimize_api(plugin, "feature", instruction="fewer steps")

        assert result.completion_reason is not None and result.completion_reason.value == "changed"
        assert git("rev-parse", "try/feature~1", cwd=plugin.repo) == tip
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""
        diff = git("diff", tip, "try/feature", cwd=plugin.repo)
        assert "-steps: 20" in diff and "+steps: 7" in diff
        assert commit_message(plugin, "try/feature").startswith("clo-change:")

    def test_a_clean_checked_out_branch_follows_the_commit(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(plugin, "--branch", "main", "--instruction", "fewer steps")
        assert done.exit_code == 0, done.stderr

        assert git("rev-parse", "HEAD", cwd=plugin.repo) == _tip(plugin.repo, "main")
        assert (plugin.repo / "surfaces" / "sampler.yaml").read_text().startswith("steps: 7")
        assert git("status", "--porcelain", "--", ".", ":!.clo-worktrees", ":!clo/output", cwd=plugin.repo) == ""

    def test_a_dirty_checked_out_branch_is_refused(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        tip = _tip(plugin.repo, "main")
        (plugin.repo / "plugin" / "run.py").write_text("print('edited')\n")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(
                plugin, "--branch", "main", "--instruction", "x", "--output", "json"
            )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "DIRTY_CHECKOUT"
        assert _tip(plugin.repo, "main") == tip

    def test_a_change_that_burns_out_its_checks_leaves_nothing(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        tip = _tip(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [STRAY]}):
            done = optimize_cli(
                plugin, "--branch", "try/feature", "--instruction", "x", "--output", "json"
            )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "change_abandoned"
        assert _tip(plugin.repo, "try/feature") == tip
        assert _output_entries(plugin.repo) == []

    def test_a_conversation_that_replies_stop_to_a_change_leaves_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        tip = _tip(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, stop_on=frozenset({"exp-001"})):
            done = optimize_cli(
                plugin, "--branch", "try/feature", "--instruction", "x", "--output", "json"
            )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "change_abandoned"
        assert _tip(plugin.repo, "try/feature") == tip
        assert _output_entries(plugin.repo) == []

    def test_a_branch_checked_out_in_another_worktree_is_refused(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        git("worktree", "add", str(tmp_path / "other"), "try/feature", cwd=plugin.repo)
        tip = _tip(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            done = optimize_cli(
                plugin, "--branch", "try/feature", "--instruction", "x", "--output", "json"
            )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "BRANCH_IN_USE"
        assert _tip(plugin.repo, "try/feature") == tip
        assert _output_entries(plugin.repo) == []

    def test_a_commit_that_cannot_reach_the_branch_keeps_the_output(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        tip = _tip(plugin.repo, "main")
        sampler = plugin.repo / "surfaces" / "sampler.yaml"

        def operator_edits(_wt: Path) -> None:
            sampler.write_text("steps: 99\n")

        with scripted_run(plugin, {"exp-001": [steps(7)]}, after_evaluation=operator_edits):
            done = optimize_cli(
                plugin, "--branch", "main", "--instruction", "x", "--output", "json"
            )

        assert done.exit_code == 1
        error = stderr_error(done)
        assert error["code"] == "BRANCH_MOVED"
        message = str(error["message"])
        sha = next(word for word in message.split() if len(word) == 40)
        assert git("cat-file", "-t", sha, cwd=plugin.repo) == "commit"
        assert "clo/output" in message and _output_files(plugin.repo)
        assert _tip(plugin.repo, "main") == tip
        assert sampler.read_text() == "steps: 99\n"

    def test_an_instruction_with_no_edit_commits_an_unchanged_tree_with_new_output(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        tip = _tip(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [lambda wt: None]}):
            optimize_api(plugin, "feature", instruction="just run it")

        assert git("rev-parse", "try/feature^{tree}", cwd=plugin.repo) == git(
            "rev-parse", f"{tip}^{{tree}}", cwd=plugin.repo
        )
        assert "CLO-Output-Dir" in commit_message(plugin, "try/feature")

    def test_the_same_run_without_an_instruction_is_a_check_burnout(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
        _make_branch(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [lambda wt: None]}):
            optimize_api(plugin, "feature")

        message = commit_message(plugin, "try/feature")
        assert message.startswith("clo-abandoned:") and "check_burnout" in message


class TestScoring:
    def test_an_unjudged_evaluation_commits_the_edit_unscored(self, tmp_path: Path) -> None:
        plugin, _ = seed_recording_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [steps(15)]}, env={DECLARED_SECRET: "x"}):
            result = optimize_api(plugin, "feature", instruction="x")

        message = commit_message(plugin, "try/feature")
        assert message.startswith("clo-change:")
        assert "CLO-Outcome: unscored" in message and "CLO-Output-Dir" in message
        assert "CLO-Primary-After" not in message
        assert result.scoring_error is None

    def test_an_evaluator_that_raises_still_commits_and_reports_a_scoring_error(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = seed_recording_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [steps(14)]}, env={DECLARED_SECRET: "x"}):
            result = optimize_api(plugin, "feature", instruction="x")

        message = commit_message(plugin, "try/feature")
        assert "CLO-Outcome: unscored" in message
        assert result.scoring_error


class TestSuppliedFiles:
    FILES = {"data/a.txt": b"alpha\n", "data/blob.bin": bytes([0, 255, 1, 128]), "clo/x.txt": b"x"}

    def test_files_land_in_the_commit_tree_byte_for_byte(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            optimize_api(plugin, "feature", instruction="x", supplied=self.FILES)

        assert {"data/a.txt", "data/blob.bin", "clo/x.txt"} <= set(tree_files(plugin, "try/feature"))
        blob = subprocess.run(
            ["git", "show", "try/feature:data/blob.bin"], cwd=plugin.repo, capture_output=True
        ).stdout
        assert blob == self.FILES["data/blob.bin"]

    def test_an_ignored_supplied_file_is_committed_with_the_builders_additions_and_deletions(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        (plugin.repo / ".gitignore").write_text("*.bin\n")
        add_and_commit("ignore binaries", cwd=plugin.repo)
        _make_branch(plugin.repo, "try/feature")
        before = set(tree_files(plugin, "try/feature"))
        blob = bytes([0, 255, 1, 128])
        edit = both(write("surfaces/new.yaml", "added: 1\n"), delete("surfaces/extra.yaml"))

        with scripted_run(plugin, {"exp-001": [edit]}):
            result = optimize_api(plugin, "feature", instruction="x", supplied={"data/blob.bin": blob})

        assert result.completion_reason is not None and result.completion_reason.value == "changed"
        assert set(tree_files(plugin, "try/feature")) == (
            before | {"data/blob.bin", "surfaces/new.yaml"}
        ) - {"surfaces/extra.yaml"}
        shown = subprocess.run(
            ["git", "show", "try/feature:data/blob.bin"], cwd=plugin.repo, capture_output=True
        )
        assert shown.stdout == blob

    def test_the_evaluator_reads_the_supplied_policy(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        seen = tmp_path / "seen-policy.yaml"
        evaluator = plugin.repo / "clo" / "evaluator.py"
        evaluator.write_text(
            evaluator.read_text().replace(
                "root = Path(args.plugin_dir)",
                "root = Path(args.plugin_dir)\n"
                f"Path({str(seen)!r}).write_text((root / 'clo' / 'policy.yaml').read_text())",
            )
        )
        add_and_commit("record policy", cwd=plugin.repo)
        _make_branch(plugin.repo, "try/feature")
        supplied_policy = (plugin.repo / "clo" / "policy.yaml").read_text() + "# supplied\n"

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            optimize_api(
                plugin,
                "feature",
                instruction="x",
                supplied={"clo/policy.yaml": supplied_policy.encode()},
            )

        assert seen.read_text() == supplied_policy
        assert file_at(plugin, "try/feature", "clo/policy.yaml") == supplied_policy.rstrip("\n")

    def test_the_builder_cannot_edit_a_supplied_file(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        tip = _tip(plugin.repo, "try/feature")
        tamper = write("data/a.txt", "changed\n")

        def edit(wt: Path) -> None:
            steps(7)(wt)
            tamper(wt)

        with scripted_run(plugin, {"exp-001": [edit]}):
            done = optimize_cli(
                plugin,
                "--branch",
                "try/feature",
                "--instruction",
                "x",
                "--file",
                f"data/a.txt={_write(tmp_path, 'a.txt', 'alpha')}",
                "--output",
                "json",
            )

        assert done.exit_code == 1
        assert _tip(plugin.repo, "try/feature") == tip


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text)
    return path


class TestTheRunLock:
    def test_a_held_lock_refuses_the_run(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        lock_dir = plugin.repo / ".clo-worktrees"
        lock_dir.mkdir()
        with (lock_dir / "run.lock").open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with scripted_run(plugin, {"exp-001": [steps(7)]}):
                done = optimize_cli(
                    plugin, "--branch", "try/feature", "--instruction", "x", "--output", "json"
                )

        assert done.exit_code == 1
        assert stderr_error(done)["code"] == "RUN_IN_PROGRESS"

    def test_a_lock_held_by_a_killed_process_is_free(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        lock_dir = plugin.repo / ".clo-worktrees"
        lock_dir.mkdir()
        holder = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import fcntl,sys,time;"
                "h=open(sys.argv[1],'w');fcntl.flock(h,fcntl.LOCK_EX);print('x',flush=True);"
                "time.sleep(60)",
                str(lock_dir / "run.lock"),
            ],
            stdout=subprocess.PIPE,
        )
        assert holder.stdout is not None
        holder.stdout.readline()
        holder.kill()
        holder.wait()

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            result = optimize_api(plugin, "feature", instruction="x")

        assert result.completion_reason is not None and result.completion_reason.value == "changed"


class TestOrphans:
    def test_a_killed_runs_worktree_and_output_are_removed_and_foreigners_survive(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p")
        _make_branch(plugin.repo, "try/feature")
        repo = plugin.repo
        orphan = repo / ".clo-worktrees" / "wt-20200101T000000-exp-001"
        git("worktree", "add", "--detach", str(orphan), "main", cwd=repo)
        stale = repo / "clo" / "output" / "20200101T000000" / "exp-001" / "1"
        stale.mkdir(parents=True)
        (stale / "media.bin").write_bytes(b"1")
        foreign = repo / "clo" / "output" / "x"
        foreign.mkdir(parents=True)
        (foreign / "keep.txt").write_text("mine")
        lookalike = repo / ".clo-worktrees" / "wt-20200102T000000-exp-001"
        lookalike.mkdir()
        (lookalike / "keep.txt").write_text("mine")

        with scripted_run(plugin, {"exp-001": [steps(7)]}):
            optimize_api(plugin, "feature", instruction="x")

        assert not orphan.exists()
        assert not (repo / "clo" / "output" / "20200101T000000" / "exp-001").exists()
        assert (foreign / "keep.txt").read_text() == "mine"
        assert (lookalike / "keep.txt").read_text() == "mine"


def test_a_change_card_records_the_edit_and_score(tmp_path: Path) -> None:
    plugin = seed_plugin(tmp_path / "p")
    _make_branch(plugin.repo, "try/feature")

    with scripted_run(plugin, {"exp-001": [steps(7)]}):
        result: RunResult = optimize_api(plugin, "feature", instruction="x")

    assert json.loads(result.model_dump_json())["branch"] == "try/feature"
    assert f"CLO-Primary-After: {SEVEN_STEPS_SCORE}" in commit_message(plugin, "try/feature")
    assert len(branch_commits(plugin, "try/feature")) == len(branch_commits(plugin, "main")) + 1
