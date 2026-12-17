"""A change to the measured files while they are measured never becomes a scored commit (#105 R3).

The plugin's runner and evaluator (``tests/measured_workload.py``) read the surface, compute their
answer, and only then change a file, so every score is plausible for the files the platform read.
The change is an edit, an addition or a deletion of a surface file, made by the runner, by the
evaluator, or (in-process, as a tool or hook would) while the conversation writes its lesson. The
loop runs for real on the loopback stub gateway (``tests/scripted_run.py``). Expected scores come
from the formula in ``tests/git_record_support.py``.

What a halt must look like beyond "not recorded" is left to the CLI slice: these tests assert
the run did not complete, its completion reason is ``halted``, and Git holds no measurement of
the drifted files.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from clo.core.git_ops import get_experiment_log
from clo.models.experiment import CompletionReason, RunStatus
from tests import measured_workload as wl
from tests.git_record_support import (
    SEVEN_STEPS_SCORE,
    Edit,
    Plugin,
    branch_commits,
    caller_state,
    delete,
    experiment_branch,
    file_at,
    git,
    seed_plugin,
    steps,
    tree_files,
    work_on_own_branch,
    write,
)
from tests.scripted_run import optimize_api, scripted_run

SAMPLER = "surfaces/sampler.yaml"
EXTRA = "surfaces/extra.yaml"
LORA = "surfaces/lora.yaml"


@dataclass(frozen=True)
class Drift:
    """One way of changing the measured files: as a platform op, as an in-process edit, and how
    to tell from a commit's tree that the change did not get in."""

    op: wl.Op
    in_process: Edit
    kept_out: Callable[[Plugin, str], bool]


DRIFTS = {
    "edit": Drift(
        wl.edit(SAMPLER, "steps: 3\n"),
        steps(3),
        lambda p, sha: file_at(p, sha, SAMPLER) != "steps: 3",
    ),
    "add": Drift(
        wl.add(LORA, "rank: 8\n"),
        write(LORA, "rank: 8\n"),
        lambda p, sha: LORA not in tree_files(p, sha),
    ),
    "delete": Drift(
        wl.delete(EXTRA),
        delete(EXTRA),
        lambda p, sha: EXTRA in tree_files(p, sha),
    ),
}


class TestADriftedCandidateIsNeverScored:
    """After the runner, after the evaluator, and after the lesson, for each kind of change."""

    @pytest.mark.parametrize("op", sorted(DRIFTS))
    @pytest.mark.parametrize("stage", ["runner", "evaluator", "lesson"])
    def test_the_change_halts_the_run_and_no_commit_holds_it(
        self, tmp_path: Path, stage: str, op: str
    ) -> None:
        drift = DRIFTS[op]
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        plan: wl.Plan = {} if stage == "lesson" else {stage: {"exp:1": [drift.op]}}
        workload = wl.install(plugin, tmp_path / "ledger.log", plan)

        with scripted_run(
            plugin,
            {"exp-001": [steps(7)]},
            after_evaluation=drift.in_process if stage == "lesson" else None,
        ):
            result = optimize_api(plugin, "run-drift")

        assert len(workload.executions()) == 1
        assert result.status == RunStatus.aborted
        assert result.completion_reason is CompletionReason.halted
        branch = experiment_branch("run-drift")
        assert get_experiment_log(branch, cwd=plugin.repo) == []
        assert all(drift.kept_out(plugin, sha) for sha in branch_commits(plugin, branch))


class TestAnEarlierValidResultAndTheOperatorsFilesSurviveALaterDrift:
    def test_the_first_experiment_stays_recorded_and_nothing_of_the_operator_changes(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=2)
        workload = wl.install(
            plugin, tmp_path / "ledger.log", {"runner": {"exp:2": [DRIFTS["add"].op]}}
        )
        work_on_own_branch(plugin, "operator-work")
        before = caller_state(plugin)

        with scripted_run(plugin, {"exp-001": [steps(7)], "exp-002": [steps(5)]}):
            result = optimize_api(plugin, "run-keep")

        assert [r["n"] for r in workload.executions()] == [1, 2]
        assert (result.status, result.completion_reason) == (
            RunStatus.aborted,
            CompletionReason.halted,
        )
        branch = experiment_branch("run-keep")
        records = get_experiment_log(branch, cwd=plugin.repo)
        assert [(r.experiment_id, r.outcome, r.primary_after) for r in records] == [
            ("exp-001", "success", SEVEN_STEPS_SCORE)
        ]
        assert branch_commits(plugin, branch)[-1] == records[0].commit_sha
        kept = (plugin.repo / "clo" / "output" / "run-keep" / "exp-001").rglob("result.bin")
        assert [p.read_bytes() for p in kept] == [b"exp-1"]
        assert caller_state(plugin) == before


class TestADriftedBaselineIsNeverRecorded:
    @pytest.mark.parametrize(
        ("stage", "op"), [("runner", "add"), ("runner", "delete"), ("evaluator", "edit")]
    )
    def test_the_run_halts_before_any_conversation_and_leaves_no_branch(
        self, tmp_path: Path, stage: str, op: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        wl.install(plugin, tmp_path / "ledger.log", {stage: {"baseline:1": [DRIFTS[op].op]}})
        before = caller_state(plugin)

        with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
            result = optimize_api(plugin, "run-base")

        assert result.status == RunStatus.aborted
        assert result.completion_reason is CompletionReason.halted
        assert git("branch", "--list", "clo/experiments/*", cwd=plugin.repo) == ""
        assert run.conversations == 0
        assert caller_state(plugin) == before
