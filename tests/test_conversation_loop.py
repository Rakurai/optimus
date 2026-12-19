"""One SDK conversation per iteration, through ``clo optimize`` (slice: one conversation per
iteration; R1, R3 to R6 and the acceptance example).

Every test runs the real loop and the real Claude Agent SDK CLI against the loopback stub gateway
in ``tests/scripted_run.py``, with synthetic credentials and an egress trap in place. Scores come
from the evaluator formula in ``tests/git_record_support.py`` (seed 0.55, 7 steps 0.875).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.git_ops import get_experiment_log
from tests.git_record_support import (
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
    branch_commits,
    commit_message,
    delete,
    experiment_branch,
    file_at,
    seed_plugin,
    steps,
    tree_files,
    worktree_paths,
    write,
)
from tests.scripted_run import (
    ScriptedRun,
    append_policy,
    optimize_cli,
    scripted_run,
)

ADAPTER = "tests.fixtures.conversation_adapter:ConversationAdapter"
FILE_TOOLS = {"Read", "Write", "Edit", "Glob", "Grep", "StructuredOutput"}


def _json(done: Result) -> dict[str, object]:
    assert done.exit_code == 0, done.stderr
    return json.loads(done.stdout)


class TestAStopDecisionEndsTheRunBeforeAnyEditIsEvaluated:
    def test_stop_at_the_first_turn_ends_the_run_with_agent_stop_and_records_nothing(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)

        with scripted_run(plugin, {"exp-001": [steps(7)]}, stop_on=frozenset({"exp-001"})) as run:
            done = optimize_cli(plugin, "--run-id", "run-stop", "--output", "json")

        result = _json(done)
        assert (result["status"], result["stop_reason"]) == ("completed", "agent_stop")
        assert result["total_experiments"] == 0
        assert run.kinds("exp-001") == ["opening"]
        assert get_experiment_log(experiment_branch("run-stop"), cwd=plugin.repo) == []
        branch = experiment_branch("run-stop")
        (seed,) = branch_commits(plugin, branch)
        assert commit_message(plugin, seed).startswith("seed plugin")
        assert [p.resolve() for p in worktree_paths(plugin)] == [plugin.repo.resolve()]
        assert file_at(plugin, branch, "surfaces/sampler.yaml") == "steps: 20"


class TestTheCheckStageSendsObjectionsBackInTheSameConversation:
    """R4. Check caps 0 and 1 give exactly 1 and 2 attempts; exhaustion abandons."""

    STRAY = write("plugin/stray.txt", "outside the declared surface\n")

    def _abandoning_run(self, tmp_path: Path, cap: int) -> tuple[Plugin, ScriptedRun, Result]:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        append_policy(plugin, f"  check_retry_cap: {cap}\n")
        with scripted_run(plugin, {"exp-001": [self.STRAY]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-cap", "--output", "json")
        return plugin, run, done

    @pytest.mark.parametrize(("cap", "attempts"), [(0, 1), (1, 2)])
    def test_exhausting_the_cap_abandons_after_exactly_cap_plus_one_attempts(
        self, tmp_path: Path, cap: int, attempts: int
    ) -> None:
        plugin, run, done = self._abandoning_run(tmp_path, cap)

        _json(done)

        (record,) = get_experiment_log(experiment_branch("run-cap"), cwd=plugin.repo)
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "check_burnout"
        assert record.abandon_attempts == attempts
        assert run.kinds("exp-001") == ["opening", *["check"] * (attempts - 1)]

    def test_the_framework_floor_names_the_stray_path_and_a_corrected_edit_passes(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        script = {"exp-001": [self.STRAY, both(steps(7), delete("plugin/stray.txt"))]}

        with scripted_run(plugin, script, hypotheses={"exp-001": ["stray", "fixed"]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-floor", "--output", "json")

        _json(done)
        check = run.turns_of("exp-001")[1]
        assert check.kind == "check"
        assert "plugin/stray.txt" in check.text
        (record,) = get_experiment_log(experiment_branch("run-floor"), cwd=plugin.repo)
        assert (record.hypothesis, record.primary_after) == ("fixed", SEVEN_STEPS_SCORE)
        assert "plugin/stray.txt" not in tree_files(plugin, record.commit_sha)


class TestANonComparableRunGoesBackAsARepairTurn:
    """R5."""

    def test_the_runner_failure_is_described_and_a_repaired_edit_is_evaluated_and_committed(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        script = {"exp-001": [steps(0), steps(7)]}

        with scripted_run(plugin, script, hypotheses={"exp-001": ["broken", "repaired"]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-fix", "--output", "json")

        _json(done)
        assert run.kinds("exp-001") == ["opening", "repair", "evaluation"]
        assert "sampler steps must be positive" in run.turns_of("exp-001")[1].text
        (record,) = get_experiment_log(experiment_branch("run-fix"), cwd=plugin.repo)
        assert (record.hypothesis, record.primary_after) == ("repaired", SEVEN_STEPS_SCORE)
        assert file_at(plugin, record.commit_sha, "surfaces/sampler.yaml") == "steps: 7"

    @pytest.mark.parametrize(("cap", "attempts"), [(0, 1), (1, 2)])
    def test_exhausting_the_repair_cap_abandons_with_repair_burnout(
        self, tmp_path: Path, cap: int, attempts: int
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        append_policy(plugin, f"  repair_attempts_cap: {cap}\n")

        with scripted_run(plugin, {"exp-001": [steps(0)]}) as run:
            done = optimize_cli(plugin, "--run-id", "run-burn", "--output", "json")

        _json(done)
        (record,) = get_experiment_log(experiment_branch("run-burn"), cwd=plugin.repo)
        assert record.outcome == "abandoned"
        assert record.abandon_reason == "repair_burnout"
        assert record.abandon_attempts == cap
        assert run.kinds("exp-001") == ["opening", *["repair"] * (attempts - 1)]
