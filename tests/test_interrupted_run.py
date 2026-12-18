"""Behavior of an interrupted run (slice: an interrupt leaves no trace).

An interrupt is a ``KeyboardInterrupt`` raised from a mocked Role (during the proposal) or from the
mocked success evaluator (after the platform evaluated the candidate), inside the real ``optimize``.
The tests read Git and the file system directly. Expected scores come from the evaluator formula
in ``tests/git_record_support.py``: baseline 0.55, 7 steps 0.875, 5 steps 0.925.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from click.testing import Result

import clo
from clo.core.git_ops import get_experiment_log
from tests.git_helpers import add_and_commit
from clo.models.experiment import RunStatus
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Edit,
    Plugin,
    branch_commits,
    caller_state,
    commit_message,
    experiment_branch,
    file_at,
    interrupt,
    leave_killed_attempt,
    policy_yaml,
    run_optimization,
    seed_plugin,
    steps,
    work_on_own_branch,
    working_tree_bytes,
    worktree_paths,
)
from tests.scripted_run import optimize_cli, scripted_run

FIVE_STEPS_SCORE = 0.925

DURING_PROPOSAL = "during-proposal"
AFTER_EVALUATION = "after-evaluation"
INTERRUPT_POINTS = [DURING_PROPOSAL, AFTER_EVALUATION]


def _interrupted_run(plugin: Plugin, run_id: str, exp_id: str, point: str) -> None:
    """Run ``optimize`` and interrupt ``exp_id`` at ``point``."""
    candidate = steps(5)
    script: dict[str, list[Edit]] = {exp_id: [interrupt if point == DURING_PROPOSAL else candidate]}
    hook = interrupt if point == AFTER_EVALUATION else None
    with pytest.raises(KeyboardInterrupt):
        run_optimization(plugin, run_id, script, after_evaluation=hook)


def _allow_two_iterations(plugin: Plugin) -> None:
    (plugin.repo / "clo" / "policy.yaml").write_text(policy_yaml(2))
    add_and_commit("allow two iterations", cwd=plugin.repo)


class TestAnInterruptLeavesTheEngineersCheckoutAsItWas:
    """R3."""

    @pytest.mark.parametrize("point", INTERRUPT_POINTS)
    def test_branch_working_tree_and_refs_are_unchanged(self, tmp_path: Path, point: str) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        work_on_own_branch(plugin, "engineer/wip")
        before = caller_state(plugin)

        _interrupted_run(plugin, "run-int", "exp-001", point)

        assert caller_state(plugin) == before
        assert before.branch == "engineer/wip"

    @pytest.mark.parametrize("point", INTERRUPT_POINTS)
    def test_the_interrupted_attempt_leaves_no_commit(self, tmp_path: Path, point: str) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        _interrupted_run(plugin, "run-int", "exp-001", point)

        branch = experiment_branch("run-int")
        seed, baseline = branch_commits(plugin, branch)
        assert commit_message(plugin, seed).startswith("seed plugin")
        assert "CLO-Baseline: measured" in commit_message(plugin, baseline)
        assert get_experiment_log(branch, cwd=plugin.repo) == []

    @pytest.mark.parametrize("point", INTERRUPT_POINTS)
    def test_the_attempts_worktree_and_run_output_are_removed(
        self, tmp_path: Path, point: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        _interrupted_run(plugin, "run-int", "exp-001", point)

        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert list((plugin.repo / ".clo-worktrees").glob("*")) == []
        assert not (plugin.repo / "clo" / "output" / "run-int" / "exp-001").exists()

    def test_no_production_path_moves_the_callers_branch(self) -> None:
        """The run loop and every other module must not check a branch out in the caller's
        checkout. ``git_ops`` keeps its two branch helpers for tests and fixtures only."""
        source_root = Path(clo.__file__).parent
        offenders: list[str] = []
        for path in sorted(source_root.rglob("*.py")):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name in {"checkout_branch", "create_branch", "checkout", "switch"}:
                    inside_definition = path.name == "git_ops.py" and _inside_branch_helper(
                        tree, node
                    )
                    if not inside_definition:
                        offenders.append(f"{path.relative_to(source_root)}:{node.lineno} {name}")
        assert offenders == []


def _inside_branch_helper(tree: ast.Module, call: ast.Call) -> bool:
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in {"create_branch", "checkout_branch"}:
            if any(inner is call for inner in ast.walk(fn)):
                return True
    return False


class TestARestartAfterAnInterruptContinuesFromTheLastCompletedExperiment:
    """R4."""

    @pytest.mark.parametrize("point", INTERRUPT_POINTS)
    def test_the_next_experiment_takes_the_interrupted_id_and_the_completed_parent(
        self, tmp_path: Path, point: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-int", {"exp-001": [steps(7)]})
        _allow_two_iterations(plugin)
        _interrupted_run(plugin, "run-int", "exp-002", point)

        result = run_optimization(plugin, "run-int", {"exp-002": [steps(5)]})

        branch = experiment_branch("run-int")
        first, second = get_experiment_log(branch, cwd=plugin.repo)
        assert result.status == RunStatus.completed
        assert [first.experiment_id, second.experiment_id] == ["exp-001", "exp-002"]
        assert (first.primary_before, first.primary_after) == (BASELINE_SCORE, SEVEN_STEPS_SCORE)
        assert (second.primary_before, second.primary_after) == (SEVEN_STEPS_SCORE, FIVE_STEPS_SCORE)
        assert file_at(plugin, second.commit_sha, "surfaces/sampler.yaml") == "steps: 5"

    @pytest.mark.parametrize("point", INTERRUPT_POINTS)
    def test_the_record_holds_only_the_baseline_and_the_completed_experiments(
        self, tmp_path: Path, point: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-int", {"exp-001": [steps(7)]})
        _allow_two_iterations(plugin)
        _interrupted_run(plugin, "run-int", "exp-002", point)
        run_optimization(plugin, "run-int", {"exp-002": [steps(5)]})

        branch = experiment_branch("run-int")
        messages = [commit_message(plugin, sha) for sha in branch_commits(plugin, branch)]

        assert len(messages) == 4
        assert messages[0].startswith("seed plugin")
        assert "CLO-Baseline: measured" in messages[1]
        assert "CLO-Experiment: exp-001" in messages[2]
        assert "CLO-Experiment: exp-002" in messages[3]
        assert sum("CLO-Experiment: exp-002" in m for m in messages) == 1
        assert plugin.baseline_evaluations() == 1

    @pytest.mark.parametrize("point", INTERRUPT_POINTS)
    def test_the_recorded_media_of_earlier_experiments_is_untouched(
        self, tmp_path: Path, point: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-int", {"exp-001": [steps(7)]})
        output = plugin.repo / "clo" / "output" / "run-int"
        recorded = working_tree_bytes(output)
        audit = recorded.pop("audit.jsonl")
        assert recorded
        _allow_two_iterations(plugin)

        _interrupted_run(plugin, "run-int", "exp-002", point)
        run_optimization(plugin, "run-int", {"exp-002": [steps(5)]})

        kept = working_tree_bytes(output)
        assert {path: kept.get(path) for path in recorded} == recorded
        assert kept["audit.jsonl"].startswith(audit)

    def test_a_restart_discards_what_a_killed_attempt_left_behind(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        run_optimization(plugin, "run-int", {"exp-001": [steps(7)]})
        _allow_two_iterations(plugin)
        leave_killed_attempt(plugin, "run-int", "exp-002")

        result = run_optimization(plugin, "run-int", {"exp-002": [steps(5)]})

        records = get_experiment_log(experiment_branch("run-int"), cwd=plugin.repo)
        assert result.status == RunStatus.completed
        assert [r.experiment_id for r in records] == ["exp-001", "exp-002"]
        assert records[1].primary_before == SEVEN_STEPS_SCORE
        assert file_at(plugin, records[1].commit_sha, "surfaces/sampler.yaml") == "steps: 5"
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        output = plugin.repo / "clo" / "output" / "run-int" / "exp-002"
        leaf = plugin.repo / "clo" / "output" / records[1].output_subpath
        assert leaf.parent == output
        assert list(output.iterdir()) == [leaf]
        assert (leaf / "result.bin").read_bytes() != b"partial"


class TestTheCommandReportsAnInterruptAndTheRunStaysContinuable:
    """R3, R4 at the ``clo optimize`` entry point. Exit 130 is the interrupt status; exit 2 stays
    reserved for halts."""

    def _optimize(self, plugin: Plugin, *extra: str) -> Result:
        with scripted_run(plugin, {"exp-001": [interrupt]}):
            return optimize_cli(plugin, *extra)

    def test_text_output_names_the_run_and_how_to_continue_it(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        done = self._optimize(plugin, "--run-id", "run-int")

        assert done.exit_code == 130
        stderr = done.stderr
        assert "Interrupted" in stderr
        assert "--run-id run-int" in stderr

    def test_json_output_is_a_cli_error_with_the_interrupted_code(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        done = self._optimize(plugin, "--run-id", "run-int", "--output", "json")

        assert done.exit_code == 130
        errors = [
            json.loads(line)
            for line in done.stderr.splitlines()
            if line.startswith("{") and '"code"' in line
        ]
        assert [e["code"] for e in errors] == ["interrupted"]
        assert "run-int" in errors[0]["message"]

    def test_a_generated_run_id_is_reported_and_continues_with_the_same_id(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)

        done = self._optimize(plugin)

        match = re.search(r"--run-id (run-\d{8}-\d{6})", done.stderr)
        assert match is not None
        result = run_optimization(plugin, match.group(1), {"exp-001": [steps(7)]})
        records = get_experiment_log(experiment_branch(match.group(1)), cwd=plugin.repo)
        assert result.status == RunStatus.completed
        assert [(r.experiment_id, r.primary_before) for r in records] == [
            ("exp-001", BASELINE_SCORE)
        ]
