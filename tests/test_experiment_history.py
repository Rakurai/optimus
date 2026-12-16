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
    derive_experiment_log,
    derive_measured_parent_score,
    derive_stall_count,
    parse_commit_message,
)
from clo.core.git_ops import (
    commit_abandoned,
    commit_experiment,
    create_branch,
    get_head_sha,
)
from clo.models.experiment import BaselineRecord, ExperimentRecord
from clo.models.policy import Policy
from clo.skills.history_explorer import search_experiments

BRANCH = "clo/experiments/run-test"


def _make_record(
    exp_id: str,
    outcome: Literal["success", "revise", "abandoned"],
    primary_after: float | None,
    metrics_after: dict[str, float] | None = None,
) -> ExperimentRecord:
    return ExperimentRecord(
        run_id="run-test",
        experiment_id=exp_id,
        outcome=outcome,
        hypothesis=f"Hypothesis for {exp_id}",
        change_description="test",
        primary_metric="f1",
        primary_before=0.5,
        primary_after=primary_after,
        metrics_after=metrics_after or ({"f1": primary_after} if primary_after else {}),
    )


def _make_policy(direction: str = "maximize") -> Policy:
    return Policy(
        objective={"primary_metric": "f1", "direction": direction},
    )


class TestParseCommitMessage:
    def test_roundtrip_success(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="Add column header anchoring",
            change_description="Updated prompt with column anchoring.",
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
        assert record.outcome == "success"
        assert record.hypothesis == "Add column header anchoring"
        assert record.change_description == "Updated prompt with column anchoring."
        assert record.primary_metric == "field_f1"
        assert record.primary_before == 0.812
        assert record.primary_after == 0.846
        assert record.lesson == "Column anchoring improves recall."
        assert record.metrics_before == {"field_f1": 0.812}
        assert record.metrics_after == {"field_f1": 0.846}
        assert record.commit_sha == sha

    def test_roundtrips_full_metric_vector(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-1",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="h",
            change_description="c",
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

    def test_parses_without_metrics_block(self) -> None:
        """Pre-cutover commits (no clo-metrics block, no CLO-Schema) still parse."""
        message = (
            "clo-exp: hypothesis\n\n"
            "Hypothesis:\nh\n\n"
            "Change:\nc\n\n"
            "Result:\nf1: 0.5 → 0.7\n\n"
            "CLO-Run: run-1\n"
            "CLO-Experiment: exp-001\n"
            "CLO-Outcome: success\n"
            "CLO-Primary-Metric: f1\n"
            "CLO-Primary-Before: 0.5\n"
            "CLO-Primary-After: 0.7\n"
        )
        record = parse_commit_message(message)
        assert record is not None
        assert record.metrics_before == {"f1": 0.5}
        assert record.metrics_after == {"f1": 0.7}
        assert record.schema_version is None

    def test_roundtrip_revise(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-20260511-143022",
            experiment_id="exp-003",
            outcome="revise",
            hypothesis="Reduce temperature to 0.1",
            change_description="temp: 0.7 → 0.1",
            primary_metric="field_f1",
            primary_before=0.846,
            primary_after=None,
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        record = parse_commit_message(message)

        assert record is not None
        assert record.outcome == "revise"
        assert record.primary_after is None

    def test_roundtrip_abandoned(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        from clo.core.abandon_envelope import RepairBurnoutPayload
        from clo.models.agents import FailureAnalysis

        commit_abandoned(
            run_id="run-1",
            experiment_id="exp-007",
            envelope=RepairBurnoutPayload(
                final_failure=FailureAnalysis(
                    diagnosis="3 repair attempts all failed",
                    repair_target="repair",
                    repair_direction="give up",
                ),
                repair_attempts=3,
            ),
            output_subpath="run-1/exp-007",
            branch=BRANCH,
            cwd=git_repo,
        )
        message = git.Repo(git_repo).head.commit.message
        record = parse_commit_message(message)
        assert record is not None
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "repair_burnout"
        assert record.output_subpath == "run-1/exp-007"
        assert record.schema_version == 1
        assert isinstance(record.abandon_envelope, RepairBurnoutPayload)
        assert record.abandon_envelope.repair_attempts == 3

    def test_output_dir_trailer_on_success(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        commit_experiment(
            run_id="run-2",
            experiment_id="exp-001",
            outcome="success",
            hypothesis="h",
            change_description="c",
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

    def test_legacy_clo_passed_returns_none(self) -> None:
        message = (
            "clo-exp: some old experiment\n\n"
            "CLO-Run: run-1\nCLO-Experiment: exp-001\n"
            "CLO-Passed: true\nCLO-Primary-Metric: f1\n"
            "CLO-Primary-Before: 0.5\nCLO-Primary-After: 0.7"
        )
        assert parse_commit_message(message) is None

    def test_missing_trailers(self) -> None:
        message = "some random commit\n\nNo structured data here."
        record = parse_commit_message(message)
        assert record is not None
        assert record.run_id == ""
        assert record.experiment_id == ""
        assert record.outcome == "success"

    def test_tolerates_opaque_fenced_block_after_trailers(self) -> None:
        """An adapter-private fenced JSON block past the trailers must not break parsing.

        Adapters with rich ``EvaluationResult.details`` round-trip their
        opaque payload through a fenced block in the success-commit body
        (parallel to the abandoned-iteration ``clo-abandon-envelope``).
        Optimus does not parse those blocks — but it must not corrupt the
        trailer extraction or pollute the four prose sections when one is
        present. Trailers reset ``current_section`` to ``None``, so any
        non-trailer lines past them are dropped cleanly regardless of fence
        content.
        """
        message = (
            "clo-exp: hypothesis\n\n"
            "Hypothesis:\nh\n\n"
            "Change:\nc\n\n"
            "Result:\nf1: 0.5 → 0.7\n\n"
            "Lesson:\nlesson text\n\n"
            "CLO-Run: run-1\n"
            "CLO-Experiment: exp-001\n"
            "CLO-Outcome: success\n"
            "CLO-Primary-Metric: f1\n"
            "CLO-Primary-Before: 0.5\n"
            "CLO-Primary-After: 0.7\n\n"
            "```clo-envelope\n"
            '{"replica_instability": 0.12, "runner_metadata": {"prompt_id": "abc"}}\n'
            "```\n"
        )
        record = parse_commit_message(message)
        assert record is not None
        assert record.outcome == "success"
        assert record.primary_after == 0.7
        assert record.hypothesis == "h"
        assert record.change_description == "c"
        assert record.lesson == "lesson text"
        # Fence content must not have been slurped into any prose section.
        assert "clo-envelope" not in record.lesson
        assert "replica_instability" not in record.lesson
        assert "```" not in record.hypothesis
        assert "```" not in record.change_description


class TestDeriveExperimentLog:
    def test_filters_non_clo_commits(self) -> None:
        raw = [
            RawCommit(sha="aaa", message="initial commit\n\nJust a setup."),
            RawCommit(
                sha="bbb",
                message="clo-exp: test\n\nCLO-Run: run-1\nCLO-Experiment: exp-001\n"
                "CLO-Outcome: success\nCLO-Primary-Metric: f1\n"
                "CLO-Primary-Before: 0.5\nCLO-Primary-After: 0.7",
            ),
        ]
        records = derive_experiment_log(raw)
        assert len(records) == 1
        assert records[0].experiment_id == "exp-001"

    def test_skips_legacy_clo_passed_commits(self) -> None:
        raw = [
            RawCommit(
                sha="aaa",
                message="clo-exp: old\n\nCLO-Run: run-1\nCLO-Experiment: exp-001\n"
                "CLO-Passed: true\nCLO-Primary-Metric: f1\n"
                "CLO-Primary-Before: 0.5\nCLO-Primary-After: 0.7",
            ),
            RawCommit(
                sha="bbb",
                message="clo-exp: new\n\nCLO-Run: run-1\nCLO-Experiment: exp-002\n"
                "CLO-Outcome: success\nCLO-Primary-Metric: f1\n"
                "CLO-Primary-Before: 0.5\nCLO-Primary-After: 0.8",
            ),
        ]
        records = derive_experiment_log(raw)
        assert len(records) == 1
        assert records[0].experiment_id == "exp-002"

    def test_empty_list(self) -> None:
        assert derive_experiment_log([]) == []


class TestDeriveBestExperiment:
    def test_best_maximize(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.7),
            _make_record("exp-002", "success", 0.9),
            _make_record("exp-003", "success", 0.8),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_best_minimize(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.7),
            _make_record("exp-002", "success", 0.3),
            _make_record("exp-003", "success", 0.5),
        ]
        policy = _make_policy("minimize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_skips_revise(self) -> None:
        experiments = [
            _make_record("exp-001", "revise", 0.99),
            _make_record("exp-002", "success", 0.6),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_skips_abandoned(self) -> None:
        experiments = [
            _make_record("exp-001", "abandoned", 0.99),
            _make_record("exp-002", "success", 0.6),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"

    def test_returns_none_when_empty(self) -> None:
        policy = _make_policy("maximize")
        assert derive_best_experiment([], policy) is None

    def test_returns_none_when_all_revise_or_abandoned(self) -> None:
        experiments = [
            _make_record("exp-001", "revise", 0.9),
            _make_record("exp-002", "abandoned", 0.8),
        ]
        policy = _make_policy("maximize")
        assert derive_best_experiment(experiments, policy) is None

    def test_exclude_predicate_filters_targeted_record(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.7),
            _make_record("exp-002", "success", 0.9),
            _make_record("exp-003", "success", 0.8),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(
            experiments,
            policy,
            exclude=lambda exp: exp.experiment_id == "exp-002",
        )
        assert best is not None
        assert best.experiment_id == "exp-003"

    def test_exclude_predicate_defaults_to_no_exclusions(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.7),
            _make_record("exp-002", "success", 0.9),
        ]
        policy = _make_policy("maximize")
        best = derive_best_experiment(experiments, policy)
        assert best is not None
        assert best.experiment_id == "exp-002"


class TestDeriveStallCount:
    def test_no_stall(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.6),
            _make_record("exp-002", "success", 0.7),
            _make_record("exp-003", "success", 0.8),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 0

    def test_stall_after_improvement(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.8),
            _make_record("exp-002", "success", 0.7),
            _make_record("exp-003", "success", 0.75),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_revise_counts_as_stall(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.8),
            _make_record("exp-002", "revise", None),
            _make_record("exp-003", "revise", None),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_abandoned_invisible_to_stall(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.8),
            _make_record("exp-002", "abandoned", None),
            _make_record("exp-003", "success", 0.9),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 0

    def test_all_revise(self) -> None:
        experiments = [
            _make_record("exp-001", "revise", None),
            _make_record("exp-002", "revise", None),
        ]
        policy = _make_policy("maximize")
        assert derive_stall_count(experiments, policy) == 2

    def test_improvement_epsilon_counts_sub_epsilon_as_stall(self) -> None:
        # Each step improves, but by less than epsilon → reads as a plateau.
        experiments = [
            _make_record("exp-001", "success", 0.800),
            _make_record("exp-002", "success", 0.801),
            _make_record("exp-003", "success", 0.802),
        ]
        policy = Policy(
            objective={"primary_metric": "f1", "direction": "maximize"},
            stop_conditions={"improvement_epsilon": 0.05},
        )
        assert derive_stall_count(experiments, policy) == 2

    def test_improvement_epsilon_above_threshold_resets(self) -> None:
        experiments = [
            _make_record("exp-001", "success", 0.80),
            _make_record("exp-002", "success", 0.90),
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
    "CLO-Outcome: success\nCLO-Primary-Metric: f1\n"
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
        assert derive_measured_parent_score([], _baseline(0.4)) == 0.4

    def test_latest_success_wins(self) -> None:
        history = [_make_record("exp-001", "success", 0.6), _make_record("exp-002", "success", 0.7)]
        assert derive_measured_parent_score(history, _baseline(0.4)) == 0.7

    def test_comparable_regression_is_carried_forward(self) -> None:
        history = [_make_record("exp-001", "success", 0.8), _make_record("exp-002", "success", 0.5)]
        assert derive_measured_parent_score(history, _baseline(0.4)) == 0.5

    def test_revise_and_abandoned_markers_do_not_move_the_parent(self) -> None:
        history = [
            _make_record("exp-001", "success", 0.6),
            _make_record("exp-002", "revise", 0.9),
            _make_record("exp-003", "abandoned", None),
        ]
        assert derive_measured_parent_score(history, _baseline(0.4)) == 0.6

    def test_only_markers_falls_back_to_baseline(self) -> None:
        history = [
            _make_record("exp-001", "revise", 0.9),
            _make_record("exp-002", "abandoned", None),
        ]
        assert derive_measured_parent_score(history, _baseline(0.4)) == 0.4

    def test_zero_success_score_is_not_replaced_by_baseline(self) -> None:
        history = [
            ExperimentRecord(
                run_id="r",
                experiment_id="exp-001",
                hypothesis="h",
                change_description="c",
                primary_after=0.0,
            )
        ]
        assert derive_measured_parent_score(history, _baseline(0.4)) == 0.0

    def test_zero_baseline_is_returned_as_zero(self) -> None:
        assert derive_measured_parent_score([], _baseline(0.0)) == 0.0

    def test_none_without_history_or_baseline(self) -> None:
        assert derive_measured_parent_score([], None) is None


class TestSearchDisplaysZeroAsAScore:
    def test_zero_primary_after_is_shown_and_none_is_not(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        records = [_make_record("exp-001", "success", 0.0), _make_record("exp-002", "revise", None)]
        monkeypatch.setattr(
            "clo.skills.history_explorer.get_experiment_log", lambda branch, cwd: records
        )
        lines = search_experiments("b", ".").splitlines()
        assert lines[0].startswith("[exp-001] SUCCESS | f1=0.0")
        assert lines[1].startswith("[exp-002] REVISE | N/A")


def _baseline(score: float | None) -> BaselineRecord:
    return BaselineRecord(
        run_id="run-test", primary_metric="f1", primary_score=score, metrics={}, commit_sha="b0"
    )


class TestDeriveApplyTarget:
    def test_the_best_success_wins_when_strictly_better_than_the_baseline(self) -> None:
        history = [_make_record("exp-001", "success", 0.6), _make_record("exp-002", "success", 0.8)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, ExperimentRecord)
        assert target.experiment_id == "exp-002"

    def test_minimize_picks_the_lowest_score(self) -> None:
        history = [_make_record("exp-001", "success", 0.4), _make_record("exp-002", "success", 0.2)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy("minimize"))
        assert isinstance(target, ExperimentRecord)
        assert target.experiment_id == "exp-002"

    def test_a_tie_with_the_baseline_is_no_improvement(self) -> None:
        history = [_make_record("exp-001", "success", 0.5)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.baseline_score == 0.5
        assert target.best_score == 0.5
        assert target.best is not None
        assert target.best.experiment_id == "exp-001"

    def test_a_lone_regression_is_no_improvement(self) -> None:
        history = [_make_record("exp-001", "success", 0.3)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.best_score == 0.3

    def test_a_lone_regression_under_minimize_is_no_improvement(self) -> None:
        history = [_make_record("exp-001", "success", 0.9)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy("minimize"))
        assert isinstance(target, NoImprovement)

    def test_no_comparable_success_carries_no_best(self) -> None:
        history = [_make_record("exp-001", "revise", 0.9), _make_record("exp-002", "abandoned", None)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.best is None
        assert target.best_score is None

    def test_zero_is_a_baseline_score(self) -> None:
        history = [_make_record("exp-001", "success", 0.1)]
        target = derive_apply_target(history, _baseline(0.0), _make_policy())
        assert isinstance(target, ExperimentRecord)

    def test_zero_is_an_experiment_score_under_minimize(self) -> None:
        history = [_make_record("exp-001", "success", 0.0)]
        target = derive_apply_target(history, _baseline(0.5), _make_policy("minimize"))
        assert isinstance(target, ExperimentRecord)

    def test_a_zero_baseline_ties_a_zero_experiment(self) -> None:
        history = [_make_record("exp-001", "success", 0.0)]
        target = derive_apply_target(history, _baseline(0.0), _make_policy())
        assert isinstance(target, NoImprovement)
        assert target.best_score == 0.0

    def test_improvement_epsilon_does_not_apply(self) -> None:
        policy = Policy(
            objective={"primary_metric": "f1", "direction": "maximize"},
            stop_conditions={"improvement_epsilon": 0.5},
        )
        history = [_make_record("exp-001", "success", 0.51)]
        assert isinstance(derive_apply_target(history, _baseline(0.5), policy), ExperimentRecord)

    def test_a_missing_baseline_is_distinguishable(self) -> None:
        history = [_make_record("exp-001", "success", 0.9)]
        assert derive_apply_target(history, None, _make_policy()) is None

    def test_an_unscored_baseline_is_distinguishable(self) -> None:
        history = [_make_record("exp-001", "success", 0.9)]
        assert derive_apply_target(history, _baseline(None), _make_policy()) is None
