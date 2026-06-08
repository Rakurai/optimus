from __future__ import annotations

from pathlib import Path

import git
import pytest

from clo.core.git_ops import (
    GitError,
    add_and_commit,
    branch_exists,
    commit_experiment,
    create_branch,
    current_branch,
    experiment_branch_name,
    generate_run_id,
    get_commit_diff,
    get_diff_stat,
    get_experiment_log,
    get_head_sha,
)
from clo.core.metrics_envelope import read as read_metrics_envelope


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
        branch = experiment_branch_name("run-20260511-143022")
        create_branch(branch, cwd=git_repo)

        (git_repo / "prompt.md").write_text("improved prompt")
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
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-003",
            outcome="revise",
            hypothesis="Reduce extraction temperature",
            change_description="config.extraction.temperature: 0.7 → 0.3",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=None,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        assert "CLO-Outcome: revise" in message
        assert "CLO-Primary-After: N/A" in message

    def test_writes_metrics_block_and_schema_trailer(self, git_repo: Path) -> None:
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
            cwd=git_repo,
        )
        message = str(git.Repo(git_repo).head.commit.message)
        assert "CLO-Schema: 1" in message
        assert "```clo-metrics" in message
        before, after = read_metrics_envelope(message)
        assert before == {"field_f1": 0.812, "latency_p95_ms": 4200.0}
        assert after == {"field_f1": 0.846, "latency_p95_ms": 4350.0}

    def test_revise_with_metrics(self, git_repo: Path) -> None:
        (git_repo / "config.json").write_text('{"temp": 0.5}')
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
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        assert "CLO-Outcome: revise" in message


class TestExperimentLog:
    def test_get_experiment_log(self, git_repo: Path) -> None:
        branch = experiment_branch_name("run-test")
        create_branch(branch, cwd=git_repo)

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
