from __future__ import annotations

from pathlib import Path

import pytest

from clo.core.experiment_history import (
    RawCommit,
    derive_best_experiment,
    derive_experiment_log,
    derive_stall_count,
    parse_commit_message,
)
from clo.core.git_ops import (
    commit_experiment,
    get_head_sha,
    init_repo,
    run_git,
)
from clo.models.experiment import ExperimentRecord
from clo.models.policy import Policy


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    init_repo(tmp_path)
    (tmp_path / "README.md").write_text("# Test\n")
    run_git("add", "-A", cwd=tmp_path)
    run_git("commit", "-m", "initial commit", cwd=tmp_path)
    return tmp_path


def _make_record(
    exp_id: str,
    passed: bool,
    primary_after: float | None,
    metrics_after: dict[str, float] | None = None,
) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id=exp_id,
        passed=passed,
        hypothesis=f"Hypothesis for {exp_id}",
        change_description="test",
        primary_metric="f1",
        primary_before=0.5,
        primary_after=primary_after,
        metrics_after=metrics_after or ({"f1": primary_after} if primary_after else {}),
    )


def _make_policy(
    direction: str = "maximize", constraints: dict[str, float] | None = None
) -> Policy:
    return Policy(
        objective={"primary_metric": "f1", "direction": direction},
        constraints=constraints or {},
    )


class TestParseCommitMessage:
    def test_roundtrip_passed(self, git_repo: Path) -> None:
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            passed=True,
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
        assert record.passed is True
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
            passed=False,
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

        assert record.passed is False
        assert record.primary_after is None

    def test_missing_trailers(self) -> None:
        message = "some random commit\n\nNo structured data here."
        record = parse_commit_message(message)
        assert record.run_id == ""
        assert record.experiment_id == ""
        assert record.passed is False


class TestDeriveExperimentLog:
    def test_filters_non_clo_commits(self) -> None:
        raw = [
            RawCommit(sha="aaa", message="initial commit\n\nJust a setup."),
            RawCommit(
                sha="bbb",
                message="clo-exp: test\n\nCLO-Run: run-1\nCLO-Experiment: exp-001\n"
                "CLO-Passed: true\nCLO-Primary-Metric: f1\n"
                "CLO-Primary-Before: 0.5\nCLO-Primary-After: 0.7",
            ),
        ]
        records = derive_experiment_log(raw)
        assert len(records) == 1
        assert records[0].experiment_id == "exp-001"

    def test_empty_list(self) -> None:
        assert derive_experiment_log([]) == []


class TestDeriveBestExperiment:
    def test_best_maximize(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.7),
            _make_record("exp-002", True, 0.9),
            _make_record("exp-003", True, 0.8),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_best_minimize(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.7),
            _make_record("exp-002", True, 0.3),
            _make_record("exp-003", True, 0.5),
        ]
        policy = _make_policy("minimize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_skips_failed(self) -> None:
        experiments = [
            _make_record("exp-001", False, 0.99),
            _make_record("exp-002", True, 0.6),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_skips_constraint_violations(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.9, {"f1": 0.9, "latency_ms": 6000}),
            _make_record("exp-002", True, 0.7, {"f1": 0.7, "latency_ms": 3000}),
        ]
        policy = _make_policy("maximize", constraints={"latency_ms": 5000})
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_returns_none_when_empty(self) -> None:
        policy = _make_policy("maximize")
        assert derive_best_experiment([], policy) is None

    def test_returns_none_when_all_failed(self) -> None:
        experiments = [
            _make_record("exp-001", False, 0.9),
            _make_record("exp-002", False, 0.8),
        ]
        policy = _make_policy("maximize")
        assert derive_best_experiment(experiments, policy) is None


class TestDeriveStallCount:
    def test_no_stall(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.6),
            _make_record("exp-002", True, 0.7),
            _make_record("exp-003", True, 0.8),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 0

    def test_stall_after_improvement(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.8),
            _make_record("exp-002", True, 0.7),
            _make_record("exp-003", True, 0.75),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_failed_experiments_count_as_stall(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.8),
            _make_record("exp-002", False, None),
            _make_record("exp-003", False, None),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_all_failed(self) -> None:
        experiments = [
            _make_record("exp-001", False, None),
            _make_record("exp-002", False, None),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_constraint_violation_counts_as_stall(self) -> None:
        experiments = [
            _make_record("exp-001", True, 0.8, {"f1": 0.8, "latency_ms": 3000}),
            _make_record("exp-002", True, 0.9, {"f1": 0.9, "latency_ms": 6000}),
        ]
        policy = _make_policy("maximize", constraints={"latency_ms": 5000})
        assert derive_stall_count(experiments, policy) == 1
