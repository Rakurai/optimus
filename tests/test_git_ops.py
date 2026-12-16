from __future__ import annotations

from pathlib import Path

import git
import pytest

from clo.core.git_ops import (
    GitError,
    add_and_commit,
    branch_exists,
    commit_baseline,
    commit_experiment,
    commit_tree_to_branch,
    create_branch,
    create_branch_ref,
    current_branch,
    experiment_branch_name,
    generate_run_id,
    get_commit_diff,
    get_diff_stat,
    get_experiment_log,
    get_head_sha,
    get_raw_experiment_commits,
    snapshot_surface,
)
from clo.core.experiment_history import derive_baseline
from clo.core.metrics_envelope import read as read_metrics_envelope
from clo.models.manifest import SurfaceEntry

BRANCH = "clo/experiments/run-test"


class TestBranchOps:
    def test_create_and_check_branch(self, git_repo: Path) -> None:
        create_branch("feature/test", cwd=git_repo)
        assert current_branch(cwd=git_repo) == "feature/test"
        assert branch_exists("feature/test", cwd=git_repo)

    def test_branch_not_exists(self, git_repo: Path) -> None:
        assert not branch_exists("nonexistent", cwd=git_repo)

    def test_get_head_sha(self, git_repo: Path) -> None:
        sha = get_head_sha(cwd=git_repo)
        assert len(sha) == 40
        assert all(c in "0123456789abcdef" for c in sha)


class TestDiff:
    def test_diff_stat_with_changes(self, git_repo: Path) -> None:
        (git_repo / "new_file.txt").write_text("hello")
        baseline = get_head_sha(cwd=git_repo)
        add_and_commit("add file", cwd=git_repo)
        changed = get_diff_stat(cwd=git_repo, baseline=baseline)
        assert "new_file.txt" in changed

    def test_diff_stat_no_changes(self, git_repo: Path) -> None:
        baseline = get_head_sha(cwd=git_repo)
        changed = get_diff_stat(cwd=git_repo, baseline=baseline)
        assert changed == []

    def test_get_commit_diff(self, git_repo: Path) -> None:
        (git_repo / "file.txt").write_text("content")
        add_and_commit("add file", cwd=git_repo)
        sha = get_head_sha(cwd=git_repo)
        diff = get_commit_diff(sha, cwd=git_repo)
        assert "+content" in diff


class TestCommitExperiment:
    def test_success_experiment(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)

        sha = commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="Preserve table row order in extraction prompt",
            change_description="Updated prompt.image_to_text with table instructions.",
            primary_metric="field_f1",
            primary_before=0.812,
            primary_after=0.846,
            metrics_before={"field_f1": 0.812, "latency_p95_ms": 4200.0},
            metrics_after={"field_f1": 0.846, "latency_p95_ms": 4350.0},
            lesson="Table structure instructions help recall.",
            branch=BRANCH,
            cwd=git_repo,
        )
        assert len(sha) == 40

        message = git.Repo(git_repo).head.commit.message
        assert "CLO-Run: run-20260511-143022" in message
        assert "CLO-Experiment: exp-001" in message
        assert "CLO-Outcome: success" in message
        assert "CLO-Primary-Metric: field_f1" in message
        assert "CLO-Primary-Before: 0.812" in message
        assert "CLO-Primary-After: 0.846" in message
        assert "Hypothesis:" in message
        assert "Preserve table row order" in message

    def test_revise_experiment(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-003",
            outcome="revise",
            hypothesis="Reduce extraction temperature",
            change_description="config.extraction.temperature: 0.7 → 0.3",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=None,
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        assert "CLO-Outcome: revise" in message
        assert "CLO-Primary-After: N/A" in message

    def test_writes_metrics_block_and_schema_trailer(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="Preserve table row order",
            change_description="Updated prompt.",
            primary_metric="field_f1",
            primary_before=0.812,
            primary_after=0.846,
            metrics_before={"field_f1": 0.812, "latency_p95_ms": 4200.0},
            metrics_after={"field_f1": 0.846, "latency_p95_ms": 4350.0},
            branch=BRANCH,
            cwd=git_repo,
        )
        message = str(git.Repo(git_repo).head.commit.message)
        assert "CLO-Schema: 1" in message
        assert "```clo-metrics" in message
        before, after = read_metrics_envelope(message)
        assert before == {"field_f1": 0.812, "latency_p95_ms": 4200.0}
        assert after == {"field_f1": 0.846, "latency_p95_ms": 4350.0}

    def test_revise_with_metrics(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-002",
            outcome="revise",
            hypothesis="Lower temperature slightly",
            change_description="config.extraction.temperature: 0.7 → 0.5",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=0.840,
            metrics_before={"field_f1": 0.846},
            metrics_after={"field_f1": 0.840},
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        assert "CLO-Outcome: revise" in message


class TestCommitContents:
    def test_worktree_edits_are_not_swept_into_a_commit(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        (git_repo / "stray.txt").write_text("unrelated")
        tip_tree = git.Repo(git_repo).head.commit.tree.hexsha

        commit_experiment(
            run_id="run-test",
            experiment_id="exp-001",
            outcome="revise",
            hypothesis="h",
            change_description="c",
            primary_metric="f1",
            primary_before=0.5,
            primary_after=None,
            branch=BRANCH,
            cwd=git_repo,
        )

        commit = git.Repo(git_repo).head.commit
        assert commit.tree.hexsha == tip_tree
        assert "stray.txt" not in [b.path for b in commit.tree.traverse()]

    def test_success_commits_exactly_the_given_tree(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        (git_repo / "surface.txt").write_text("evaluated")
        tree = snapshot_surface(
            git_repo, [SurfaceEntry(id="s", kind="prompt", path="surface.txt")], parent="HEAD"
        )

        sha = commit_experiment(
            run_id="run-test",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="h",
            change_description="c",
            primary_metric="f1",
            primary_before=0.5,
            primary_after=0.6,
            branch=BRANCH,
            tree=tree,
            cwd=git_repo,
        )

        assert git.Repo(git_repo).commit(sha).tree.hexsha == tree


class TestCommitBaseline:
    def test_creates_the_branch_without_checking_it_out(self, git_repo: Path) -> None:
        start = get_head_sha(cwd=git_repo)
        initial = current_branch(cwd=git_repo)
        (git_repo / "policy.yaml").write_text("objective: {}\n")

        sha = commit_baseline(
            run_id="run-test",
            primary_metric="f1",
            metrics={"f1": 0.0},
            start=start,
            policy_path=git_repo / "policy.yaml",
            branch=BRANCH,
            cwd=git_repo,
        )

        repo = git.Repo(git_repo)
        assert current_branch(cwd=git_repo) == initial
        assert repo.heads[BRANCH].commit.hexsha == sha
        assert repo.commit(sha).parents[0].hexsha == start
        assert "policy.yaml" in [b.path for b in repo.commit(sha).tree.traverse()]
        baseline = derive_baseline(get_raw_experiment_commits(BRANCH, cwd=git_repo))
        assert baseline is not None
        assert baseline.primary_score == 0.0
        assert baseline.metrics == {"f1": 0.0}


class TestExperimentLog:
    def test_get_experiment_log(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        branch = BRANCH

        commit_experiment(
            run_id="run-test",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="First experiment",
            change_description="change 1",
            primary_metric="accuracy",
            primary_before=0.5,
            primary_after=0.7,
            metrics_before={"accuracy": 0.5},
            metrics_after={"accuracy": 0.7},
            branch=BRANCH,
            cwd=git_repo,
        )
        commit_experiment(
            run_id="run-test",
            experiment_id="exp-002",
            outcome="revise",
            hypothesis="Second experiment",
            change_description="change 2",
            primary_metric="accuracy",
            primary_before=0.7,
            primary_after=0.65,
            metrics_before={"accuracy": 0.7},
            metrics_after={"accuracy": 0.65},
            branch=BRANCH,
            cwd=git_repo,
        )

        records = get_experiment_log(branch, cwd=git_repo)
        assert len(records) == 2
        assert records[0].experiment_id == "exp-001"
        assert records[0].outcome == "success"
        assert records[1].experiment_id == "exp-002"
        assert records[1].outcome == "revise"

    def test_empty_log_nonexistent_branch(self, git_repo: Path) -> None:
        records = get_experiment_log("nonexistent", cwd=git_repo)
        assert records == []


class TestAddAndCommit:
    def test_stages_all_and_commits(self, git_repo: Path) -> None:
        (git_repo / "new.txt").write_text("hello")
        sha = add_and_commit("add new file", cwd=git_repo)
        assert len(sha) == 40
        assert git.Repo(git_repo).head.commit.message.startswith("add new file")

    def test_stages_specific_paths(self, git_repo: Path) -> None:
        (git_repo / "tracked.txt").write_text("yes")
        (git_repo / "untracked.txt").write_text("no")
        add_and_commit("add tracked only", cwd=git_repo, paths=["tracked.txt"])
        repo = git.Repo(git_repo)
        assert "untracked.txt" in repo.untracked_files

    def test_raises_git_error_on_failure(self, git_repo: Path) -> None:
        with pytest.raises(GitError):
            add_and_commit("empty", cwd=Path("/nonexistent"))


class TestUtilities:
    def test_generate_run_id(self) -> None:
        run_id = generate_run_id()
        assert run_id.startswith("run-")
        assert len(run_id) == 19

    def test_experiment_branch_name(self) -> None:
        name = experiment_branch_name("run-20260511-143022")
        assert name == "clo/experiments/run-20260511-143022"


def _surface(*paths: str, directory: bool = False) -> list[SurfaceEntry]:
    return [
        SurfaceEntry(id=f"s{i}", kind="prompt", path=p, directory=directory)
        for i, p in enumerate(paths)
    ]


def _tree_files(sha: str, cwd: Path) -> set[str]:
    out = git.Repo(cwd).git.ls_tree("-r", "--name-only", sha)
    return set(out.splitlines())


class TestSnapshotSurface:
    @pytest.fixture
    def repo(self, git_repo: Path) -> Path:
        (git_repo / "plugin").mkdir()
        (git_repo / "plugin" / "a.md").write_text("a\n")
        (git_repo / "plugin" / "b.md").write_text("b\n")
        add_and_commit("surface", cwd=git_repo)
        return git_repo

    def test_unchanged_surface_equals_parent_tree(self, repo: Path) -> None:
        parent = get_head_sha(cwd=repo)
        tree = snapshot_surface(repo, _surface("plugin/a.md"), parent=parent)
        assert tree == git.Repo(repo).commit(parent).tree.hexsha

    def test_edit_add_delete(self, repo: Path) -> None:
        parent = get_head_sha(cwd=repo)
        (repo / "plugin" / "a.md").write_text("edited\n")
        (repo / "plugin" / "c.md").write_text("new\n")
        (repo / "plugin" / "b.md").unlink()
        surface = _surface("plugin", directory=True)
        tree = snapshot_surface(repo, surface, parent=parent)
        assert _tree_files(tree, repo) == {"README.md", "plugin/a.md", "plugin/c.md"}
        assert git.Repo(repo).git.show(f"{tree}:plugin/a.md") == "edited"

    def test_unrelated_and_output_excluded_and_index_unchanged(self, repo: Path) -> None:
        parent = get_head_sha(cwd=repo)
        (repo / "stray.txt").write_text("x")
        (repo / "clo" / "output").mkdir(parents=True)
        (repo / "clo" / "output" / "r.json").write_text("{}")
        (repo / "plugin" / "a.md").write_text("edited\n")
        before = git.Repo(repo).git.diff("--cached", "--name-only")
        tree = snapshot_surface(repo, _surface("plugin/a.md"), parent=parent)
        files = _tree_files(tree, repo)
        assert "stray.txt" not in files
        assert not any(f.startswith("clo/") for f in files)
        assert git.Repo(repo).git.diff("--cached", "--name-only") == before

    def test_ignored_files_inside_a_surface_directory_are_not_recorded(self, repo: Path) -> None:
        (repo / ".gitignore").write_text("__pycache__/\nsecret.txt\n")
        add_and_commit("ignore", cwd=repo)
        parent = get_head_sha(cwd=repo)
        (repo / "plugin" / "__pycache__").mkdir()
        (repo / "plugin" / "__pycache__" / "x.pyc").write_text("bytecode")
        (repo / "plugin" / "secret.txt").write_text("token")
        (repo / "plugin" / "c.md").write_text("new\n")
        tree = snapshot_surface(repo, _surface("plugin", directory=True), parent=parent)
        assert _tree_files(tree, repo) == {
            ".gitignore",
            "README.md",
            "plugin/a.md",
            "plugin/b.md",
            "plugin/c.md",
        }

    def test_an_ignored_untracked_surface_file_is_skipped_not_an_error(self, repo: Path) -> None:
        (repo / ".gitignore").write_text("secret.txt\n")
        add_and_commit("ignore", cwd=repo)
        parent = get_head_sha(cwd=repo)
        (repo / "secret.txt").write_text("token")
        tree = snapshot_surface(repo, _surface("secret.txt"), parent=parent)
        assert tree == git.Repo(repo).commit(parent).tree.hexsha

    def test_a_tracked_surface_file_matching_an_ignore_pattern_is_still_recorded(
        self, repo: Path
    ) -> None:
        (repo / "plugin" / "notes.md").write_text("one\n")
        add_and_commit("notes", cwd=repo)
        (repo / ".gitignore").write_text("notes.md\n")
        add_and_commit("ignore", cwd=repo)
        parent = get_head_sha(cwd=repo)
        (repo / "plugin" / "notes.md").write_text("two\n")
        tree = snapshot_surface(repo, _surface("plugin/notes.md"), parent=parent)
        assert git.Repo(repo).git.show(f"{tree}:plugin/notes.md") == "two"


class TestCommitTreeToBranch:
    def test_commits_without_touching_checkout(self, repo_with_run: Path) -> None:
        repo = repo_with_run
        head_before = get_head_sha(cwd=repo)
        parent = git.Repo(repo).commit("run-branch").hexsha
        tree = git.Repo(repo).commit(parent).tree.hexsha
        sha = commit_tree_to_branch(
            tree=tree, message="m", branch="run-branch", parent=parent, cwd=repo
        )
        assert git.Repo(repo).commit("run-branch").hexsha == sha
        assert git.Repo(repo).commit(sha).parents[0].hexsha == parent
        assert get_head_sha(cwd=repo) == head_before
        assert current_branch(cwd=repo) != "run-branch"
        assert not git.Repo(repo).git.status("--porcelain")

    def test_fails_when_branch_moved(self, repo_with_run: Path) -> None:
        repo = repo_with_run
        stale = git.Repo(repo).commit("run-branch").hexsha
        tree = git.Repo(repo).commit(stale).tree.hexsha
        commit_tree_to_branch(tree=tree, message="one", branch="run-branch", parent=stale, cwd=repo)
        with pytest.raises(GitError):
            commit_tree_to_branch(
                tree=tree, message="two", branch="run-branch", parent=stale, cwd=repo
            )

    def test_create_branch_ref_rejects_existing(self, repo_with_run: Path) -> None:
        with pytest.raises(GitError):
            create_branch_ref("run-branch", at=get_head_sha(cwd=repo_with_run), cwd=repo_with_run)

    @pytest.fixture
    def repo_with_run(self, git_repo: Path) -> Path:
        create_branch_ref("run-branch", at=get_head_sha(cwd=git_repo), cwd=git_repo)
        return git_repo
