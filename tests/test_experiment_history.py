from __future__ import annotations

from pathlib import Path
from typing import Literal

import git
import pytest

from clo.core.experiment_history import (
    NoImprovement,
    RawCommit,
    derive_apply_target,
    derive_baseline,
    derive_best_experiment,
    derive_comparison,
    derive_experiment_log,
    derive_stall_count,
    parse_commit_message,
)
from clo.core.git_ops import commit_abandoned, commit_experiment, get_head_sha
from tests.git_helpers import create_branch
from clo.models.experiment import BaselineRecord, ExperimentRecord
from clo.models.policy import Policy

BRANCH = "clo/experiments/run-test"


def _make_record(
    exp_id: str,
    outcome: Literal["measured", "abandoned"],
    primary_after: float | None,
    metrics_after: dict[str, float] | None = None,
) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id=exp_id,
        outcome=outcome,
        hypothesis=f"Hypothesis for {exp_id}",
        primary_metric="f1",
        primary_before=0.5,
        primary_after=primary_after,
        metrics_after=metrics_after or ({"f1": primary_after} if primary_after else {}),
    )


def _make_policy(direction: str = "maximize") -> Policy:
    return Policy(
        objective={"primary_metric": "f1", "direction": direction},
    )


def _parent_score(history: list[ExperimentRecord], baseline: BaselineRecord) -> float:
    return derive_comparison(history, baseline).primary


class TestParseCommitMessage:
    def test_roundtrip_success(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            hypothesis="Add column header anchoring",
            primary_metric="field_f1",
            primary_before=0.812,
            primary_after=0.846,
            metrics_before={"field_f1": 0.812},
            metrics_after={"field_f1": 0.846},
            lesson="Column anchoring improves recall.",
            branch=BRANCH,
            cwd=git_repo,
        )
        sha = get_head_sha(cwd=git_repo)
        message = git.Repo(git_repo).head.commit.message
        record = parse_commit_message(message, sha=sha)

        assert record is not None
        assert record.run_id == "run-20260511-143022"
        assert record.experiment_id == "exp-001"
        assert record.outcome == "measured"
        assert record.hypothesis == "Add column header anchoring"
        assert record.primary_metric == "field_f1"
        assert record.primary_before == 0.812
        assert record.primary_after == 0.846
        assert record.lesson == "Column anchoring improves recall."
        assert record.metrics_before == {"field_f1": 0.812}
        assert record.metrics_after == {"field_f1": 0.846}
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
        commit_experiment(
            run_id="run-1",
            experiment_id="exp-001",
            hypothesis="h",
            primary_metric="f1",
            primary_before=0.5,
            primary_after=0.6,
            metrics_before={"f1": 0.5},
            metrics_after={"f1": 0.6},
            lesson=lesson,
            branch=BRANCH,
            cwd=git_repo,
        )
        record = parse_commit_message(str(git.Repo(git_repo).head.commit.message))

        assert record is not None
        assert record.lesson == lesson
        assert record.constraints == {}
        assert record.eligible is True
        assert (record.primary_after, record.metrics_before, record.metrics_after) == (
            0.6,
            {"f1": 0.5},
            {"f1": 0.6},
        )

    def test_roundtrips_full_metric_vector(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-1",
            experiment_id="exp-001",
            hypothesis="h",
            primary_metric="field_f1",
            primary_before=0.812,
            primary_after=0.846,
            metrics_before={"field_f1": 0.812, "latency_p95_ms": 4200.0},
            metrics_after={"field_f1": 0.846, "latency_p95_ms": 4350.0},
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        record = parse_commit_message(message)
        assert record is not None
        assert record.metrics_before == {"field_f1": 0.812, "latency_p95_ms": 4200.0}
        assert record.metrics_after == {"field_f1": 0.846, "latency_p95_ms": 4350.0}
        assert record.schema_version == 1

    def test_roundtrip_abandoned(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)

        commit_abandoned(
            run_id="run-1",
            experiment_id="exp-007",
            reason="repair_burnout",
            attempts=3,
            output_subpath="run-1/exp-007",
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        record = parse_commit_message(message)
        assert record is not None
        assert record.outcome == "abandoned"
        assert (record.abandon_reason, record.abandon_stage) == ("repair_burnout", "repair")
        assert record.abandon_attempts == 3
        assert record.output_subpath == "run-1/exp-007"
        assert record.schema_version == 1

    def test_output_dir_trailer_on_success(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-2",
            experiment_id="exp-001",
            hypothesis="h",
            primary_metric="f1",
            primary_before=0.5,
            primary_after=0.6,
            output_subpath="run-2/exp-001",
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        record = parse_commit_message(message)
        assert record is not None
        assert record.output_subpath == "run-2/exp-001"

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
                "CLO-Outcome: measured\nCLO-Primary-Metric: f1\n"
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


_BASELINE_MESSAGE = (
    "clo: baseline run-1\n\nCLO-Run: run-1\nCLO-Baseline: measured\n"
    "CLO-Primary-Metric: f1\nCLO-Primary-After: 0.4\nCLO-Schema: 2\n\n"
    "```clo-metrics\n"
    '{"metrics_before": {}, "metrics_after": {"f1": 0.4, "recall": 0.25}}\n'
    "```"
)

_EXP_MESSAGE = (
    "clo-exp: t\n\nCLO-Run: run-1\nCLO-Experiment: exp-001\n"
    "CLO-Outcome: measured\nCLO-Primary-Metric: f1\n"
    "CLO-Primary-Before: 0.4\nCLO-Primary-After: 0.3"
)


def _baseline(score: float | None) -> BaselineRecord:
    return BaselineRecord(run_id="run-1", primary_metric="f1", primary_score=score)


class TestDeriveBaseline:
    def test_parses_run_metric_vector_and_sha(self) -> None:
        baseline = derive_baseline([RawCommit(sha="abc", message=_BASELINE_MESSAGE)])
        assert baseline == BaselineRecord(
            run_id="run-1",
            primary_metric="f1",
            primary_score=0.4,
            metrics={"f1": 0.4, "recall": 0.25},
            commit_sha="abc",
        )

    def test_none_without_a_baseline_commit(self) -> None:
        raw = [RawCommit(sha="a", message="initial\n\nsetup")]
        assert derive_baseline(raw) is None

    def test_zero_baseline_score_is_kept(self) -> None:
        message = _BASELINE_MESSAGE.replace("Primary-After: 0.4", "Primary-After: 0.0")
        baseline = derive_baseline([RawCommit(sha="abc", message=message)])
        assert baseline is not None
        assert baseline.primary_score == 0.0

    def test_log_skips_the_baseline_commit(self) -> None:
        raw = [
            RawCommit(sha="abc", message=_BASELINE_MESSAGE),
            RawCommit(sha="def", message=_EXP_MESSAGE),
        ]
        assert [r.experiment_id for r in derive_experiment_log(raw)] == ["exp-001"]

    def test_baseline_cannot_become_best(self) -> None:
        raw = [
            RawCommit(sha="abc", message=_BASELINE_MESSAGE),
            RawCommit(sha="def", message=_EXP_MESSAGE),
        ]
        best = derive_best_experiment(derive_experiment_log(raw), _make_policy("maximize"))
        assert best is not None
        assert best.experiment_id == "exp-001"


class TestDeriveMeasuredParentScore:
    def test_baseline_when_no_success(self) -> None:
        assert _parent_score([], _baseline(0.4)) == 0.4

    def test_latest_success_wins(self) -> None:
        history = [_make_record("exp-001", "measured", 0.6), _make_record("exp-002", "measured", 0.7)]
        assert _parent_score(history, _baseline(0.4)) == 0.7

    def test_comparable_regression_is_carried_forward(self) -> None:
        history = [_make_record("exp-001", "measured", 0.8), _make_record("exp-002", "measured", 0.5)]
        assert _parent_score(history, _baseline(0.4)) == 0.5

    def test_abandoned_markers_do_not_move_the_parent(self) -> None:
        history = [
            _make_record("exp-001", "measured", 0.6),
            _make_record("exp-002", "abandoned", None),
        ]
        assert _parent_score(history, _baseline(0.4)) == 0.6

    def test_a_measurement_whose_score_is_unknown_is_never_the_comparison_point(self) -> None:
        history = [
            _make_record("exp-001", "measured", 0.6),
            _make_record("exp-002", "measured", None),
        ]
        assert _parent_score(history, _baseline(0.4)) == 0.6
        assert _parent_score(history[1:], _baseline(0.4)) == 0.4

    def test_only_markers_falls_back_to_baseline(self) -> None:
        history = [
            _make_record("exp-001", "abandoned", 0.9),
            _make_record("exp-002", "abandoned", None),
        ]
        assert _parent_score(history, _baseline(0.4)) == 0.4

    def test_zero_success_score_is_not_replaced_by_baseline(self) -> None:
        history = [
            ExperimentRecord(
                run_id="r",
                experiment_id="exp-001",
                hypothesis="h",
                primary_after=0.0,
            )
        ]
        assert _parent_score(history, _baseline(0.4)) == 0.0

    def test_zero_baseline_is_returned_as_zero(self) -> None:
        assert _parent_score([], _baseline(0.0)) == 0.0

    def test_a_baseline_without_a_usable_score_cannot_seed_a_comparison(self) -> None:
        with pytest.raises(ValueError, match="no usable primary score"):
            derive_comparison([], _baseline(None))

    @pytest.mark.parametrize("recorded", ["NaN", "inf", "-inf", "N/A"])
    def test_a_reloaded_nonfinite_score_is_not_a_comparison_point_but_zero_is(
        self, recorded: str
    ) -> None:
        def message(experiment: str, after: str) -> str:
            return (
                f"clo-exp: {experiment}\n\nCLO-Run: r\nCLO-Experiment: {experiment}\n"
                f"CLO-Outcome: measured\nCLO-Primary-Metric: f1\nCLO-Primary-After: {after}"
            )

        history = derive_experiment_log(
            [RawCommit("zero", message("exp-001", "0.0")), RawCommit("bad", message("exp-002", recorded))]
        )
        reloaded_baseline = derive_baseline(
            [
                RawCommit(
                    "base",
                    "clo-baseline\n\nCLO-Run: r\nCLO-Baseline: measured\n"
                    f"CLO-Primary-Metric: f1\nCLO-Primary-After: {recorded}",
                )
            ]
        )

        assert derive_comparison(history, _baseline(0.4)).commit_sha == "zero"
        assert derive_best_experiment(history, _make_policy()) is history[0]
        assert reloaded_baseline is not None and reloaded_baseline.primary_score is None


def _baseline(score: float | None) -> BaselineRecord:
    return BaselineRecord(
        run_id="run-test", primary_metric="f1", primary_score=score, metrics={}, commit_sha="b0"
    )


class TestDeriveApplyTarget:
    def test_the_best_success_wins_when_strictly_better_than_the_baseline(self) -> None:
        history = [_make_record("exp-001", "measured", 0.6), _make_record("exp-002", "measured", 0.8)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, ExperimentRecord)
        assert target.experiment_id == "exp-002"

    def test_minimize_picks_the_lowest_score(self) -> None:
        history = [_make_record("exp-001", "measured", 0.4), _make_record("exp-002", "measured", 0.2)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy("minimize"))
        assert isinstance(target, ExperimentRecord)
        assert target.experiment_id == "exp-002"

    def test_a_tie_with_the_baseline_is_no_improvement(self) -> None:
        history = [_make_record("exp-001", "measured", 0.5)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.baseline_score == 0.5
        assert target.best_score == 0.5
        assert target.best is not None
        assert target.best.experiment_id == "exp-001"

    def test_a_lone_regression_is_no_improvement(self) -> None:
        history = [_make_record("exp-001", "measured", 0.3)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.best_score == 0.3

    def test_a_lone_regression_under_minimize_is_no_improvement(self) -> None:
        history = [_make_record("exp-001", "measured", 0.9)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy("minimize"))
        assert isinstance(target, NoImprovement)

    def test_no_comparable_success_carries_no_best(self) -> None:
        history = [_make_record("exp-001", "abandoned", 0.9), _make_record("exp-002", "abandoned", None)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.best is None
        assert target.best_score is None

    def test_zero_is_a_baseline_score(self) -> None:
        history = [_make_record("exp-001", "measured", 0.1)]
        target = derive_apply_target(history, _baseline(0.0), _make_policy())
        assert isinstance(target, ExperimentRecord)

    def test_zero_is_an_experiment_score_under_minimize(self) -> None:
        history = [_make_record("exp-001", "measured", 0.0)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy("minimize"))
        assert isinstance(target, ExperimentRecord)

    def test_a_zero_baseline_ties_a_zero_experiment(self) -> None:
        history = [_make_record("exp-001", "measured", 0.0)]
        target = derive_apply_target(history, _baseline(0.0), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.best_score == 0.0

    def test_improvement_epsilon_does_not_apply(self) -> None:
        policy = Policy(
            objective={"primary_metric": "f1", "direction": "maximize"},
            stop_conditions={"improvement_epsilon": 0.5},
        )
        history = [_make_record("exp-001", "measured", 0.51)]
        assert isinstance(derive_apply_target(history, _baseline(0.5), policy), ExperimentRecord)

    def test_a_missing_baseline_is_distinguishable(self) -> None:
        history = [_make_record("exp-001", "measured", 0.9)]
        assert derive_apply_target(history, None, _make_policy()) is None

    def test_an_unscored_baseline_is_distinguishable(self) -> None:
        history = [_make_record("exp-001", "measured", 0.9)]
        assert derive_apply_target(history, _baseline(None), _make_policy()) is None
