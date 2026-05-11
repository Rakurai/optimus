from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.git_ops import (
    GitError,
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
    init_repo,
    parse_commit_message,
    run_git,
)
from clo.models.experiment import ExperimentDecision


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    init_repo(tmp_path)
    (tmp_path / "README.md").write_text("# Test\n")
    run_git("add", "-A", cwd=tmp_path)
    run_git("commit", "-m", "initial commit", cwd=tmp_path)
    return tmp_path


class TestRunGit:
    def test_success(self, git_repo: Path) -> None:
        result = run_git("status", cwd=git_repo)
        assert "nothing to commit" in result

    def test_failure_raises(self, git_repo: Path) -> None:
        with pytest.raises(GitError) as exc_info:
            run_git("checkout", "nonexistent-branch", cwd=git_repo)
        assert exc_info.value.returncode != 0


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
        run_git("add", "-A", cwd=git_repo)
        baseline = get_head_sha(cwd=git_repo)
        run_git("commit", "-m", "add file", cwd=git_repo)
        changed = get_diff_stat(cwd=git_repo, baseline=baseline)
        assert "new_file.txt" in changed

    def test_diff_stat_no_changes(self, git_repo: Path) -> None:
        baseline = get_head_sha(cwd=git_repo)
        changed = get_diff_stat(cwd=git_repo, baseline=baseline)
        assert changed == []

    def test_get_commit_diff(self, git_repo: Path) -> None:
        (git_repo / "file.txt").write_text("content")
        run_git("add", "-A", cwd=git_repo)
        run_git("commit", "-m", "add file", cwd=git_repo)
        sha = get_head_sha(cwd=git_repo)
        diff = get_commit_diff(sha, cwd=git_repo)
        assert "+content" in diff


class TestCommitExperiment:
    def test_promoted_experiment(self, git_repo: Path) -> None:
        branch = experiment_branch_name("run-20260511-143022")
        create_branch(branch, cwd=git_repo)

        (git_repo / "prompt.md").write_text("improved prompt")
        sha = commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            decision=ExperimentDecision.promoted,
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

        message = run_git("log", "-1", "--format=%B", cwd=git_repo)
        assert "CLO-Run: run-20260511-143022" in message
        assert "CLO-Experiment: exp-001" in message
        assert "CLO-Decision: promoted" in message
        assert "CLO-Primary-Metric: field_f1" in message
        assert "CLO-Primary-Before: 0.812" in message
        assert "CLO-Primary-After: 0.846" in message
        assert "Hypothesis:" in message
        assert "Preserve table row order" in message

    def test_failed_experiment(self, git_repo: Path) -> None:
        sha = commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-003",
            decision=ExperimentDecision.failed,
            hypothesis="Reduce extraction temperature",
            change_description="config.extraction.temperature: 0.7 → 0.3",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=None,
            failure_summary="plugin timed out after 120s",
            cwd=git_repo,
        )
        message = run_git("log", "-1", "--format=%B", cwd=git_repo)
        assert "CLO-Decision: failed" in message
        assert "CLO-Primary-After: N/A" in message
        assert "plugin timed out" in message

    def test_rejected_experiment(self, git_repo: Path) -> None:
        (git_repo / "config.json").write_text('{"temp": 0.5}')
        sha = commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-002",
            decision=ExperimentDecision.rejected,
            hypothesis="Lower temperature slightly",
            change_description="config.extraction.temperature: 0.7 → 0.5",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=0.840,
            metrics_before={"field_f1": 0.846},
            metrics_after={"field_f1": 0.840},
            cwd=git_repo,
        )
        message = run_git("log", "-1", "--format=%B", cwd=git_repo)
        assert "CLO-Decision: rejected" in message


class TestParseCommitMessage:
    def test_roundtrip_promoted(self, git_repo: Path) -> None:
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            decision=ExperimentDecision.promoted,
            hypothesis="Add column header anchoring",
            change_description="Updated prompt with column anchoring.",
            primary_metric="field_f1",
            primary_before=0.812,
            primary_after=0.846,
            metrics_before={"field_f1": 0.812},
            metrics_after={"field_f1": 0.846},
            lesson="Column anchoring improves recall.",
            cwd=git_repo,
        )
        sha = get_head_sha(cwd=git_repo)
        message = run_git("log", "-1", "--format=%B", cwd=git_repo)
        record = parse_commit_message(message, sha=sha)

        assert record.run_id == "run-20260511-143022"
        assert record.experiment_id == "exp-001"
        assert record.decision == ExperimentDecision.promoted
        assert record.hypothesis == "Add column header anchoring"
        assert record.change_description == "Updated prompt with column anchoring."
        assert record.primary_metric == "field_f1"
        assert record.primary_before == 0.812
        assert record.primary_after == 0.846
        assert record.lesson == "Column anchoring improves recall."
        assert record.metrics_before == {"field_f1": 0.812}
        assert record.metrics_after == {"field_f1": 0.846}
        assert record.commit_sha == sha

    def test_roundtrip_failed(self, git_repo: Path) -> None:
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-003",
            decision=ExperimentDecision.failed,
            hypothesis="Reduce temperature to 0.1",
            change_description="temp: 0.7 → 0.1",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=None,
            failure_summary="OOM during generation",
            cwd=git_repo,
        )
        message = run_git("log", "-1", "--format=%B", cwd=git_repo)
        record = parse_commit_message(message)

        assert record.decision == ExperimentDecision.failed
        assert record.primary_after is None

    def test_missing_trailers(self) -> None:
        message = "some random commit\n\nNo structured data here."
        record = parse_commit_message(message)
        assert record.run_id == ""
        assert record.experiment_id == ""
        assert record.decision == ExperimentDecision.failed


class TestExperimentLog:
    def test_get_experiment_log(self, git_repo: Path) -> None:
        branch = experiment_branch_name("run-test")
        create_branch(branch, cwd=git_repo)

        commit_experiment(
            run_id="run-test",
            experiment_id="exp-001",
            decision=ExperimentDecision.promoted,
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
            decision=ExperimentDecision.rejected,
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
        assert records[0].decision == ExperimentDecision.promoted
        assert records[1].experiment_id == "exp-002"
        assert records[1].decision == ExperimentDecision.rejected

    def test_empty_log_nonexistent_branch(self, git_repo: Path) -> None:
        records = get_experiment_log("nonexistent", cwd=git_repo)
        assert records == []


class TestUtilities:
    def test_generate_run_id(self) -> None:
        run_id = generate_run_id()
        assert run_id.startswith("run-")
        assert len(run_id) == 19  # run-YYYYMMDD-HHMMSS

    def test_experiment_branch_name(self) -> None:
        name = experiment_branch_name("run-20260511-143022")
        assert name == "clo/experiments/run-20260511-143022"
