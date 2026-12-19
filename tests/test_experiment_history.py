from __future__ import annotations

from pathlib import Path
from typing import Literal

import git
import pytest

from clo.core.experiment_history import (
    RawCommit,
    derive_best_experiment,
    derive_experiment_log,
    derive_stall_count,
    goal_history,
    parse_commit_message,
    recent_cards,
)
from clo.core.git_ops import branch_tip, commit_abandoned, commit_experiment
from tests.git_helpers import create_branch
from clo.models.experiment import ExperimentRecord
from clo.models.policy import Policy

BRANCH = "try/run-test"


def _make_record(
    exp_id: str,
    outcome: Literal["measured", "unscored", "abandoned"],
    primary_after: float | None,
    metrics_after: dict[str, float] | None = None,
) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id=exp_id,
        outcome=outcome,
        hypothesis=f"Hypothesis for {exp_id}",
        primary_metric="f1",
        primary_after=primary_after,
        metrics_after=metrics_after or ({"f1": primary_after} if primary_after else {}),
    )


def _make_policy(direction: str = "maximize") -> Policy:
    return Policy(
        objective={"primary_metric": "f1", "direction": direction},
    )


def _commit(repo: Path, **kwargs: object) -> str:
    tip = branch_tip(BRANCH, cwd=repo)
    fields: dict[str, object] = {
        "run_id": "run-1",
        "experiment_id": "exp-001",
        "hypothesis": "h",
        "primary_metric": "f1",
        "primary_after": 0.6,
        "branch": BRANCH,
        "tip": tip,
        "tree": git.Repo(repo).commit(tip).tree.hexsha,
        "cwd": repo,
    }
    return commit_experiment(**{**fields, **kwargs})  # type: ignore[arg-type]


def _message(repo: Path, sha: str) -> str:
    return str(git.Repo(repo).commit(sha).message)


class TestParseCommitMessage:
    def test_roundtrip_success(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        sha = _commit(
            git_repo,
            run_id="run-20260511-143022",
            hypothesis="Add column header anchoring",
            primary_metric="field_f1",
            primary_after=0.846,
            metrics_after={"field_f1": 0.846, "latency_p95_ms": 4350.0},
            lesson="Column anchoring improves recall.",
            output_subpath="run-20260511-143022/exp-001/attempt-001",
        )
        record = parse_commit_message(_message(git_repo, sha), sha=sha)

        assert record is not None
        assert record.run_id == "run-20260511-143022"
        assert record.experiment_id == "exp-001"
        assert record.outcome == "measured"
        assert record.hypothesis == "Add column header anchoring"
        assert record.primary_metric == "field_f1"
        assert record.primary_after == 0.846
        assert record.lesson == "Column anchoring improves recall."
        assert record.metrics_after == {"field_f1": 0.846, "latency_p95_ms": 4350.0}
        assert record.output_subpath == "run-20260511-143022/exp-001/attempt-001"
        assert record.schema_version == 2
        assert record.commit_sha == sha

    def test_a_lesson_quoting_record_lines_stays_narrative_and_changes_no_record_field(
        self, git_repo: Path
    ) -> None:
        create_branch(BRANCH, cwd=git_repo)
        lesson = (
            "Seen in the log:\n\nCLO-Constraint: example=failed\nCLO-Primary-After: 0.1\n\n"
            "Lesson:\n```clo-metrics\n"
            '{"metrics_before": {"f1": 9}, "metrics_after": {"f1": 9}}\n```\n\nend'
        )
        sha = _commit(git_repo, metrics_after={"f1": 0.6}, lesson=lesson)
        record = parse_commit_message(_message(git_repo, sha))

        assert record is not None
        assert record.lesson == lesson
        assert record.constraints == {}
        assert record.eligible is True
        assert (record.primary_after, record.metrics_after) == (0.6, {"f1": 0.6})

    def test_the_four_commit_formats_parse(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        change = _commit(git_repo, instruction="Lower CFG to 5", metrics_after={"f1": 0.6})
        experiment = _commit(git_repo, hypothesis="Wider net", goal="g1", metrics_after={"f1": 0.6})
        unscored = _commit(
            git_repo, primary_after=None, goal="g1", metrics_after={"other": 2.0}, evidence_ref="e"
        )
        failed = commit_abandoned(
            run_id="run-1",
            experiment_id="exp-004",
            reason="check_burnout",
            stage="check",
            hypothesis="Wider net again",
            goal="g1",
            branch=BRANCH,
            tip=branch_tip(BRANCH, cwd=git_repo),
            cwd=git_repo,
        )
        records = [
            parse_commit_message(_message(git_repo, sha), sha=sha)
            for sha in (change, experiment, unscored, failed)
        ]
        assert all(r is not None for r in records)
        c, e, u, f = records
        assert c is not None and e is not None and u is not None and f is not None
        assert (c.outcome, c.goal, c.hypothesis) == ("measured", "", "h")
        assert (e.outcome, e.goal, e.hypothesis) == ("measured", "g1", "Wider net")
        assert (u.outcome, u.primary_after, u.metrics_after, u.evidence_ref) == (
            "unscored", None, {"other": 2.0}, "e"
        )
        assert (f.outcome, f.abandon_reason, f.abandon_stage, f.hypothesis) == (
            "abandoned", "check_burnout", "check", "Wider net again"
        )

    def test_old_commits_still_parse_and_a_baseline_commit_is_not_a_card(self) -> None:
        old = (
            "clo-exp: t\n\nCLO-Run: run-1\nCLO-Experiment: exp-001\n"
            "CLO-Outcome: measured\nCLO-Primary-Metric: f1\nCLO-Primary-Before: 0.4\n"
            "CLO-Measured-Parent: abc\nCLO-Primary-After: 0.3\nCLO-Schema: 1"
        )
        baseline = (
            "clo: baseline run-1\n\nCLO-Run: run-1\nCLO-Baseline: measured\n"
            "CLO-Primary-Metric: f1\nCLO-Primary-After: 0.4\nCLO-Schema: 1"
        )
        record = parse_commit_message(old)
        assert record is not None and record.primary_after == 0.3 and record.goal == ""
        assert parse_commit_message(baseline) is None

    def test_a_message_without_a_current_outcome_is_not_an_experiment(self) -> None:
        assert parse_commit_message("some random commit\n\nNo structured data here.") is None
        assert parse_commit_message("clo-exp: old\n\nCLO-Run: r\nCLO-Passed: true") is None


class TestDeriveExperimentLog:
    def test_filters_non_clo_commits(self) -> None:
        raw = [
            RawCommit(sha="aaa", message="initial commit\n\nJust a setup."),
            RawCommit(
                sha="bbb",
                message="clo-exp: test\n\nCLO-Run: run-1\nCLO-Experiment: exp-001\n"
                "CLO-Outcome: measured\nCLO-Primary-Metric: f1\nCLO-Primary-After: 0.7",
            ),
        ]
        records = derive_experiment_log(raw)
        assert len(records) == 1
        assert records[0].experiment_id == "exp-001"

    def test_empty_list(self) -> None:
        assert derive_experiment_log([]) == []


def _raw(sha: str, goal: str | None, outcome: str = "measured") -> RawCommit:
    goal_line = f"CLO-Goal: {goal}\n" if goal else ""
    return RawCommit(
        sha=sha,
        message=f"clo-exp: t\n\nCLO-Run: r\nCLO-Experiment: {sha}\nCLO-Outcome: {outcome}\n"
        f"{goal_line}CLO-Schema: 2",
    )


class TestGoalHistory:
    def test_it_is_the_unbroken_run_at_the_tip_with_the_goal(self) -> None:
        newest_first = [_raw("e5", "g"), _raw("e4", "g", "abandoned"), _raw("e3", None),
                        _raw("e2", "g"), _raw("e1", "g")]
        assert [r.experiment_id for r in goal_history(newest_first, "g")] == ["e4", "e5"]

    def test_another_goal_or_a_foreign_commit_ends_it(self) -> None:
        foreign = RawCommit(sha="x", message="plain commit")
        assert goal_history([_raw("e2", "h"), _raw("e1", "g")], "g") == []
        assert goal_history([foreign, _raw("e1", "g")], "g") == []

    def test_recent_cards_skip_foreign_commits_and_stop_at_the_count(self) -> None:
        foreign = RawCommit(sha="x", message="plain commit")
        found = recent_cards([_raw("e3", None), foreign, _raw("e2", "g"), _raw("e1", "g")], 2)
        assert [r.experiment_id for r in found] == ["e2", "e3"]


class TestDeriveBestExperiment:
    def test_best_maximize(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.7),
            _make_record("exp-002", "measured", 0.9),
            _make_record("exp-003", "measured", 0.8),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_best_minimize(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.7),
            _make_record("exp-002", "measured", 0.3),
            _make_record("exp-003", "measured", 0.5),
        ]
        policy = _make_policy("minimize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_skips_abandoned(self) -> None:
        experiments = [
            _make_record("exp-001", "abandoned", 0.99),
            _make_record("exp-002", "measured", 0.6),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_returns_none_when_empty(self) -> None:
        policy = _make_policy("maximize")
        assert derive_best_experiment([], policy) is None

    def test_returns_none_when_all_abandoned(self) -> None:
        experiments = [
            _make_record("exp-001", "abandoned", 0.9),
            _make_record("exp-002", "abandoned", 0.8),
        ]
        policy = _make_policy("maximize")
        assert derive_best_experiment(experiments, policy) is None


class TestDeriveStallCount:
    def test_no_stall(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.6),
            _make_record("exp-002", "measured", 0.7),
            _make_record("exp-003", "measured", 0.8),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 0

    def test_stall_after_improvement(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.8),
            _make_record("exp-002", "measured", 0.7),
            _make_record("exp-003", "measured", 0.75),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_unscored_result_counts_as_stall(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.8),
            _make_record("exp-002", "measured", None),
            _make_record("exp-003", "measured", None),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_abandoned_invisible_to_stall(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.8),
            _make_record("exp-002", "abandoned", None),
            _make_record("exp-003", "measured", 0.9),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 0

    def test_all_unscored(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", None),
            _make_record("exp-002", "measured", None),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_improvement_epsilon_counts_sub_epsilon_as_stall(self) -> None:
        # Each step improves, but by less than epsilon → reads as a plateau.
        experiments = [
            _make_record("exp-001", "measured", 0.800),
            _make_record("exp-002", "measured", 0.801),
            _make_record("exp-003", "measured", 0.802),
        ]
        policy = Policy(
            objective={"primary_metric": "f1", "direction": "maximize"},
            stop_conditions={"improvement_epsilon": 0.05},
        )
        assert derive_stall_count(experiments, policy) == 2

    def test_improvement_epsilon_above_threshold_resets(self) -> None:
        experiments = [
            _make_record("exp-001", "measured", 0.80),
            _make_record("exp-002", "measured", 0.90),
        ]
        policy = Policy(
            objective={"primary_metric": "f1", "direction": "maximize"},
            stop_conditions={"improvement_epsilon": 0.05},
        )
        assert derive_stall_count(experiments, policy) == 0
