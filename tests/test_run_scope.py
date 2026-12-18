"""A run is scoped to its own records, even when its starting tree descends from other runs.

``run-a`` is measured first (baseline 0.55, ``exp-001`` at 7 steps scores 0.875). The child
``run-b`` then starts from a checkout of ``run-a``'s measured tip: its own baseline is that tree
(7 steps, 0.875) and its own ``exp-001`` at 5 steps scores 0.925. Every number the child reports
is therefore distinguishable from the parent's.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from clo.core.experiment_history import derive_baseline
from clo.core.git_ops import (
    commit_abandoned,
    commit_baseline,
    commit_experiment,
    get_experiment_log,
    get_raw_experiment_commits,
)
from clo.models.experiment import RunStatus
from clo.core.run_loop import RunResult
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Plugin,
    branch_commits,
    commit_message,
    experiment_branch,
    file_at,
    fresh_clone,
    git,
    interrupt,
    run_optimization,
    seed_plugin,
    steps,
)
from tests.run_start_support import read_cli
from tests.scripted_run import scripted_run

PARENT = "run-a"
CHILD = "run-b"
CHILD_SCORE = 0.925
PARENT_BRANCH = experiment_branch(PARENT)
CHILD_BRANCH = experiment_branch(CHILD)

Checkout = Callable[[Plugin, Path], Plugin]


def _detached(plugin: Plugin, scratch: Path) -> Plugin:
    """The plugin's own checkout, detached at the parent run's measured tip."""
    git("checkout", "--quiet", "--detach", PARENT_BRANCH, cwd=plugin.repo)
    return plugin


def _linked_worktree(plugin: Plugin, scratch: Path) -> Plugin:
    """A linked worktree of the plugin repository, detached at the parent run's measured tip."""
    linked = scratch / "linked"
    git("worktree", "add", "--quiet", "--detach", str(linked), PARENT_BRANCH, cwd=plugin.repo)
    return Plugin(repo=linked, evaluator_calls=plugin.evaluator_calls)


CHECKOUTS = [pytest.param(_detached, id="detached"), pytest.param(_linked_worktree, id="linked")]


@dataclass
class Child:
    plugin: Plugin
    start: str
    """The commit the child's checkout was at, which is the parent run's measured tip."""
    parent_ref: str
    """What the parent run's branch pointed at before the child ran."""


def _parent_run(tmp_path: Path) -> Plugin:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    run_optimization(plugin, PARENT, {"exp-001": [steps(7)]})
    return plugin


def _child_checkout(tmp_path: Path, checkout: Checkout) -> Child:
    plugin = checkout(_parent_run(tmp_path), tmp_path / "scratch")
    return Child(
        plugin,
        git("rev-parse", "HEAD", cwd=plugin.repo),
        git("rev-parse", PARENT_BRANCH, cwd=plugin.repo),
    )


def _child_run(child: Child, script_steps: dict[str, list] | None = None) -> RunResult:  # type: ignore[type-arg]
    return run_optimization(child.plugin, CHILD, script_steps or {"exp-001": [steps(5)]})


def _json(plugin: Plugin, command: str, *args: str, cwd: Path | None = None) -> object:
    done = read_cli(plugin, command, *args, "-o", "json", cwd=cwd)
    assert done.exit_code == 0, done.stderr
    return json.loads(done.stdout)


def _runs(plugin: Plugin, cwd: Path | None = None) -> dict[str, dict[str, object]]:
    listed = _json(plugin, "runs", cwd=cwd)
    assert isinstance(listed, list)
    return {entry["run_id"]: entry for entry in listed}


def _scores(records: object) -> list[tuple[object, object, object, object]]:
    assert isinstance(records, list)
    return [
        (r["run_id"], r["experiment_id"], r["primary_before"], r["primary_after"]) for r in records
    ]


@pytest.mark.parametrize("checkout", CHECKOUTS)
class TestAChildOfAMeasuredCheckoutRunsItsOwnIteration:
    """R1: the child is not finished by what its starting tree inherited."""

    def test_the_one_iteration_child_executes_its_own_first_experiment(
        self, tmp_path: Path, checkout: Checkout
    ) -> None:
        child = _child_checkout(tmp_path, checkout)

        result = _child_run(child)

        assert result.status is RunStatus.completed
        assert result.total_experiments == 1
        assert [(e.run_id, e.experiment_id) for e in result.experiments] == [(CHILD, "exp-001")]
        assert result.best_experiment is not None
        assert (result.best_experiment.primary_before, result.best_experiment.primary_after) == (
            SEVEN_STEPS_SCORE,
            CHILD_SCORE,
        )
        experiment_runs = [d for d in child.plugin.evaluated_dirs() if "-exp-" in d.name]
        assert [d.name for d in experiment_runs][-1] == f"wt-{CHILD}-exp-001"

    def test_the_branch_starts_at_its_own_baseline_on_the_starting_content(
        self, tmp_path: Path, checkout: Checkout
    ) -> None:
        child = _child_checkout(tmp_path, checkout)

        _child_run(child)

        repo = child.plugin.repo
        baseline = git("rev-parse", f"{CHILD_BRANCH}~1", cwd=repo)
        assert git("rev-parse", f"{baseline}^", cwd=repo) == child.start
        assert file_at(child.plugin, baseline, "surfaces/sampler.yaml") == "steps: 7"
        assert f"CLO-Run: {CHILD}" in commit_message(child.plugin, baseline).splitlines()
        assert git("rev-parse", PARENT_BRANCH, cwd=repo) == child.parent_ref
        found = derive_baseline(get_raw_experiment_commits(CHILD_BRANCH, cwd=repo))
        assert found is not None
        assert (found.run_id, found.commit_sha, found.primary_score) == (
            CHILD,
            baseline,
            SEVEN_STEPS_SCORE,
        )
        records = get_experiment_log(CHILD_BRANCH, cwd=repo)
        assert [(r.run_id, r.experiment_id) for r in records] == [(CHILD, "exp-001")]

    def test_every_reader_reports_the_childs_own_run(
        self, tmp_path: Path, checkout: Checkout
    ) -> None:
        child = _child_checkout(tmp_path, checkout)
        _child_run(child)
        plugin = child.plugin
        child_tip = git("rev-parse", CHILD_BRANCH, cwd=plugin.repo)
        child_baseline = git("rev-parse", f"{CHILD_BRANCH}~1", cwd=plugin.repo)

        assert _scores(_json(plugin, "history")) == [(CHILD, "exp-001", 0.875, CHILD_SCORE)]
        assert _scores(_json(plugin, "history", "--run", PARENT)) == [
            (PARENT, "exp-001", BASELINE_SCORE, SEVEN_STEPS_SCORE)
        ]
        shown = _json(plugin, "show", "exp-001")
        assert isinstance(shown, dict)
        assert (shown["run_id"], shown["primary_before"], shown["primary_after"]) == (
            CHILD,
            SEVEN_STEPS_SCORE,
            CHILD_SCORE,
        )
        runs = _runs(plugin)
        assert (runs[CHILD]["measured"], runs[CHILD]["abandoned"]) == (1, 0)
        child_record = runs[CHILD]["baseline"]
        assert isinstance(child_record, dict)
        assert (child_record["run_id"], child_record["commit_sha"]) == (CHILD, child_baseline)
        assert child_record["primary_score"] == SEVEN_STEPS_SCORE
        parent_record = runs[PARENT]["baseline"]
        assert isinstance(parent_record, dict)
        assert parent_record["primary_score"] == BASELINE_SCORE
        assert (runs[PARENT]["measured"], runs[PARENT]["abandoned"]) == (1, 0)
        state = _json(plugin, "status")
        assert isinstance(state, dict)
        assert (state["run_id"], state["total_experiments"]) == (CHILD, 1)
        applied = _json(plugin, "apply")
        assert isinstance(applied, dict)
        assert applied["applied"] is True
        assert (applied["experiment"], applied["commit"], applied["branch"]) == (
            "exp-001",
            child_tip,
            CHILD_BRANCH,
        )
        assert (applied["baseline_score"], applied["primary_after"]) == (
            SEVEN_STEPS_SCORE,
            CHILD_SCORE,
        )


class TestAChildWithOnlyABaselineHasNothingMeasured:
    """The failing baseline-only case: the child was interrupted before its first result."""

    @staticmethod
    def _baseline_only(tmp_path: Path) -> Child:
        """A child run recorded through Git alone: its baseline and nothing after it."""
        child = _child_checkout(tmp_path, _detached)
        repo = child.plugin.repo
        commit_baseline(
            run_id=CHILD,
            primary_metric="score",
            metrics={"score": SEVEN_STEPS_SCORE},
            start=child.start,
            parent=child.start,
            policy=file_at(child.plugin, child.start, "clo/policy.yaml").encode() + b"\n",
            branch=CHILD_BRANCH,
            cwd=repo,
        )
        return child

    def test_history_runs_and_status_show_no_inherited_experiment(self, tmp_path: Path) -> None:
        child = self._baseline_only(tmp_path)
        plugin = child.plugin

        assert _json(plugin, "history") == []
        runs = _runs(plugin)
        assert (runs[CHILD]["measured"], runs[CHILD]["abandoned"]) == (0, 0)
        baseline = runs[CHILD]["baseline"]
        assert isinstance(baseline, dict)
        assert (baseline["run_id"], baseline["primary_score"]) == (CHILD, SEVEN_STEPS_SCORE)
        assert baseline["commit_sha"] == git("rev-parse", CHILD_BRANCH, cwd=plugin.repo)
        state = _json(plugin, "status")
        assert isinstance(state, dict)
        assert state["total_experiments"] == 0
        assert state["best_experiment"] is None

    def test_apply_compares_nothing_against_the_parents_results(self, tmp_path: Path) -> None:
        child = self._baseline_only(tmp_path)
        before = git("rev-parse", "HEAD", cwd=child.plugin.repo)

        applied = _json(child.plugin, "apply")

        assert isinstance(applied, dict)
        assert applied["applied"] is False
        assert applied["reason"] == "no_improvement"
        assert applied["branch"] == CHILD_BRANCH
        assert applied["baseline_score"] == SEVEN_STEPS_SCORE
        assert applied["best_experiment"] is None
        assert git("rev-parse", "HEAD", cwd=child.plugin.repo) == before

    def test_continuing_the_run_executes_its_own_first_experiment(self, tmp_path: Path) -> None:
        child = self._baseline_only(tmp_path)

        result = _child_run(child)

        assert result.status is RunStatus.completed
        assert [(e.run_id, e.experiment_id) for e in result.experiments] == [(CHILD, "exp-001")]
        assert result.total_experiments == 1
        assert _scores(_json(child.plugin, "history")) == [
            (CHILD, "exp-001", SEVEN_STEPS_SCORE, CHILD_SCORE)
        ]
        evaluated = [d.name for d in child.plugin.evaluated_dirs() if "-exp-" in d.name]
        assert evaluated[-1] == f"wt-{CHILD}-exp-001"

    def test_a_second_continuation_of_a_finished_child_runs_nothing_more(
        self, tmp_path: Path
    ) -> None:
        child = _child_checkout(tmp_path, _detached)
        _child_run(child)
        evaluations = len(child.plugin.evaluated_dirs())

        again = _child_run(child)

        assert again.total_experiments == 1
        assert [e.experiment_id for e in again.experiments] == ["exp-001"]
        assert len(child.plugin.evaluated_dirs()) == evaluations


class TestARunReadFromAFreshCloneIsScopedToo:
    def test_remote_only_refs_report_each_runs_own_records(self, tmp_path: Path) -> None:
        child = _child_checkout(tmp_path, _detached)
        _child_run(child)
        clone = fresh_clone(child.plugin, tmp_path / "scratch")

        history = _json(child.plugin, "history", "--run", CHILD, cwd=clone)
        runs = _runs(child.plugin, cwd=clone)
        shown = _json(child.plugin, "show", "exp-001", "--run", CHILD, cwd=clone)

        assert _scores(history) == [(CHILD, "exp-001", SEVEN_STEPS_SCORE, CHILD_SCORE)]
        assert [(r["measured"], r["abandoned"]) for r in runs.values()] == [(1, 0), (1, 0)]
        baseline = runs[CHILD]["baseline"]
        assert isinstance(baseline, dict)
        assert (baseline["run_id"], baseline["primary_score"]) == (CHILD, SEVEN_STEPS_SCORE)
        assert runs[CHILD]["ref"] == f"origin/{CHILD_BRANCH}"
        assert isinstance(shown, dict)
        assert (shown["run_id"], shown["primary_before"]) == (CHILD, SEVEN_STEPS_SCORE)

    def test_a_clone_cut_inside_the_run_keeps_what_it_can_read_and_no_inherited_record(
        self, tmp_path: Path
    ) -> None:
        child = _child_checkout(tmp_path, _detached)
        _child_run(child)
        scratch = tmp_path / "shallow"
        scratch.mkdir()
        shallow = scratch / "clone"
        git(
            "clone", "--quiet", "--depth", "1", "--no-single-branch",
            f"file://{child.plugin.repo}", str(shallow), cwd=scratch,
        )  # fmt: skip

        history = _json(child.plugin, "history", "--run", CHILD, cwd=shallow)
        runs = _runs(child.plugin, cwd=shallow)

        assert _scores(history) == [(CHILD, "exp-001", SEVEN_STEPS_SCORE, CHILD_SCORE)]
        assert (runs[CHILD]["measured"], runs[CHILD]["abandoned"]) == (1, 0)
        assert runs[CHILD]["baseline"] is None


class TestOtherRunsMarkersMetricsAndBudgetsAreNotInherited:
    """The Git-level scope: an abandonment marker and a measurement above the child's baseline."""

    def test_the_log_of_a_run_forked_from_another_runs_tip_holds_only_its_own_records(
        self, git_repo: Path
    ) -> None:
        parent = experiment_branch("run-p")
        child = experiment_branch("run-c")
        start = git("rev-parse", "HEAD", cwd=git_repo)
        commit_baseline(
            run_id="run-p", primary_metric="f1", metrics={"f1": 0.1, "aux": 1.0}, start=start,
            parent=start, policy=b"p: 1\n", branch=parent, cwd=git_repo,
        )  # fmt: skip
        commit_experiment(
            run_id="run-p", experiment_id="exp-001", hypothesis="parent win",
            primary_metric="f1", primary_before=0.1, primary_after=0.9,
            metrics_before={"f1": 0.1}, metrics_after={"f1": 0.9}, branch=parent, cwd=git_repo,
        )  # fmt: skip
        commit_abandoned(
            run_id="run-p", experiment_id="exp-002", reason="check_burnout", attempts=3,
            branch=parent, cwd=git_repo,
        )  # fmt: skip
        parent_tip = git("rev-parse", parent, cwd=git_repo)
        commit_baseline(
            run_id="run-c", primary_metric="f1", metrics={"f1": 0.4}, start=parent_tip,
            parent=parent_tip, policy=b"p: 1\n", branch=child, cwd=git_repo,
        )  # fmt: skip

        baseline_only = get_raw_experiment_commits(child, cwd=git_repo)
        assert get_experiment_log(child, cwd=git_repo) == []
        found = derive_baseline(baseline_only)
        assert found is not None
        assert (found.run_id, found.primary_score, found.metrics) == ("run-c", 0.4, {"f1": 0.4})

        commit_experiment(
            run_id="run-c", experiment_id="exp-001", hypothesis="child try",
            primary_metric="f1", primary_before=0.4, primary_after=0.5,
            metrics_before={"f1": 0.4}, metrics_after={"f1": 0.5}, branch=child, cwd=git_repo,
        )  # fmt: skip

        records = get_experiment_log(child, cwd=git_repo)
        assert [(r.run_id, r.experiment_id, r.outcome) for r in records] == [
            ("run-c", "exp-001", "measured")
        ]
        assert [(r.run_id, r.experiment_id, r.outcome) for r in get_experiment_log(parent, cwd=git_repo)] == [
            ("run-p", "exp-001", "measured"),
            ("run-p", "exp-002", "abandoned"),
        ]
        again = derive_baseline(get_raw_experiment_commits(child, cwd=git_repo))
        assert again is not None and again.run_id == "run-c"
