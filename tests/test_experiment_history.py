from __future__ import annotations

from pathlib import Path
from typing import Literal

import git

from clo.cli.record_json import record_json
from clo.core.experiment_history import (
    RawCommit,
    derive_best_experiment,
    derive_stall_count,
    goal_history,
    parse_commit_message,
    recent_cards,
)
from clo.core.git_ops import branch_tip, commit_experiment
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


class TestNoFormatVersion:
    def test_a_parsed_record_has_no_schema_version_field(self, git_repo: Path) -> None:
        create_branch(BRANCH, cwd=git_repo)
        record = parse_commit_message(_message(git_repo, _commit(git_repo)))

        assert record is not None
        assert "schema_version" not in record.model_dump()
        assert "schema_version" not in record_json(record, evidence_is_available=False)

    def test_a_commit_with_the_old_trailer_parses_to_the_same_record(
        self, git_repo: Path
    ) -> None:
        create_branch(BRANCH, cwd=git_repo)
        message = _message(git_repo, _commit(git_repo, metrics_after={"f1": 0.6}))
        bare = "\n".join(line for line in message.split("\n") if "CLO-Schema" not in line)
        legacy = bare.replace("CLO-Run: run-1\n", "CLO-Run: run-1\nCLO-Schema: 2\n", 1)
        assert "CLO-Schema: 2" in legacy

        assert parse_commit_message(legacy) == parse_commit_message(bare)


def _raw(sha: str, goal: str | None, outcome: str = "measured") -> RawCommit:
    goal_line = f"CLO-Goal: {goal}\n" if goal else ""
    return RawCommit(
        sha=sha,
        message=f"clo-exp: t\n\nCLO-Run: r\nCLO-Experiment: {sha}\nCLO-Outcome: {outcome}\n"
        f"{goal_line}".rstrip(),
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


class TestDeriveStallCount:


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

