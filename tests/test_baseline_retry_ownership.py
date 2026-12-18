"""Which baseline leaves a retry may advance past, and which it must leave alone (#162).

Reuses the scenario of ``test_baseline_evidence``. Only the claim recorded when a leaf was
exclusively created authorizes advancing past it: a directory that merely exists, whatever its
name, and a leftover worktree, never do.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from clo.adapters.base_adapter import claim_output_leaf
from clo.models.evaluation import ExecutionConfig

from tests import test_baseline_evidence as evidence
from tests.git_record_support import branch_commits, caller_state, commit_message, experiment_branch
from tests.run_start_support import run_branches, stderr_error

scenario = evidence.scenario
Scenario = evidence.Scenario

PREEXISTING = b"already here"
INTERRUPTED = b"what a killed baseline wrote"


def _baseline_evidence(scenario: Scenario) -> str:
    """The evidence reference on the baseline commit, whatever experiments follow it."""
    (baseline,) = [
        sha
        for sha in branch_commits(scenario.plugin, experiment_branch(evidence.RUN))
        if "CLO-Baseline: measured" in commit_message(scenario.plugin, sha)
    ]
    (ref,) = [
        line.removeprefix("CLO-Evidence: ")
        for line in commit_message(scenario.plugin, baseline).splitlines()
        if line.startswith("CLO-Evidence: ")
    ]
    return ref


def _occupy(scenario: Scenario, attempt: str, name: str = "media.bin") -> Path:
    leaf = scenario.run_dir() / "baseline" / attempt
    leaf.mkdir(parents=True)
    (leaf / name).write_bytes(PREEXISTING)
    return leaf


def _killed_baseline(scenario: Scenario, attempt: str | None) -> Path:
    """What a killed baseline execution leaves: a registered worktree and, when it got as far as
    claiming its leaf through the platform's claim, that leaf with partial output."""
    repo = scenario.plugin.repo
    worktree = repo / ".clo-worktrees" / f"wt-{evidence.RUN}-baseline"
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(worktree), "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    if attempt is not None:
        baseline = scenario.run_dir() / "baseline"
        leaf = claim_output_leaf(
            ExecutionConfig(
                policy_path=repo / "policy.yaml",
                trace_dir=worktree / "traces",
                run_id=evidence.RUN,
                experiment_id="baseline",
                attempt_id=attempt,
                experiment_dir=baseline,
                output_dir=baseline / attempt,
            )
        )
        assert leaf is not None
        (leaf / "partial.bin").write_bytes(INTERRUPTED)
    return worktree


class TestAnOccupiedNextLeafIsNeverSkipped:
    def test_a_preexisting_leaf_after_a_retained_attempt_refuses_without_advancing(
        self, scenario: Scenario
    ) -> None:
        scenario.command("evaluator-fails")
        earlier = scenario.attempts()
        occupied = _occupy(scenario, "attempt-002")

        done = scenario.command("ok")

        assert done.exit_code == evidence.EXIT_REFUSED, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert (occupied / "media.bin").read_bytes() == PREEXISTING
        assert not (occupied.parent / "attempt-003").exists()
        assert evidence._kept(earlier, scenario.attempts())
        assert [e["mode"] for e in scenario.baseline_executions()] == ["evaluator-fails"]
        assert run_branches(scenario.plugin) == []

    def test_a_look_alike_worktree_directory_git_does_not_know_authorizes_nothing(
        self, scenario: Scenario
    ) -> None:
        occupied = _occupy(scenario, "attempt-001")
        (scenario.plugin.repo / ".clo-worktrees" / f"wt-{evidence.RUN}-baseline").mkdir(
            parents=True
        )

        done = scenario.command("ok")

        assert done.exit_code == evidence.EXIT_REFUSED, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert (occupied / "media.bin").read_bytes() == PREEXISTING
        assert scenario.baseline_executions() == []

    def test_a_claim_that_loses_a_race_leaves_no_record_that_would_later_skip_it(
        self, scenario: Scenario
    ) -> None:
        scenario.command("foreign-claim")

        again = scenario.command("ok")

        assert again.exit_code == evidence.EXIT_REFUSED, again.stdout
        assert stderr_error(again)["code"] == "OUTPUT_CLAIMED"
        (foreign,) = (scenario.run_dir() / "baseline").rglob("foreign.bin")
        assert foreign.read_bytes() == evidence.FOREIGN
        assert scenario.baseline_executions() == []


class TestAnOrphanedBaselineExecutionIsRetainedAndRetried:
    def test_an_orphan_killed_before_it_claimed_does_not_authorize_skipping_a_foreign_leaf(
        self, scenario: Scenario
    ) -> None:
        worktree = _killed_baseline(scenario, None)
        empty = scenario.run_dir() / "baseline" / "attempt-001"
        empty.mkdir(parents=True)

        done = scenario.command("ok")

        assert done.exit_code == evidence.EXIT_REFUSED, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert empty.is_dir()
        assert not (empty.parent / "attempt-002").exists()
        assert scenario.baseline_executions() == []
        assert not worktree.exists()

    def test_an_orphan_killed_before_it_claimed_leaves_a_foreign_file_untouched(
        self, scenario: Scenario
    ) -> None:
        _killed_baseline(scenario, None)
        occupied = _occupy(scenario, "attempt-001")

        done = scenario.command("ok")

        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert (occupied / "media.bin").read_bytes() == PREEXISTING
        assert scenario.baseline_executions() == []

    def test_the_killed_attempts_leaf_is_kept_and_the_retry_takes_the_next_one(
        self, scenario: Scenario
    ) -> None:
        worktree = _killed_baseline(scenario, "attempt-001")

        done = scenario.command("ok")

        assert done.exit_code == 0, done.stderr
        attempts = scenario.attempts()
        assert attempts["baseline/attempt-001"] == {"partial.bin": INTERRUPTED}
        assert set(attempts) == {"baseline/attempt-001", "baseline/attempt-002"}
        assert not worktree.exists()
        assert len(scenario.baseline_executions()) == 1

    def test_the_orphan_after_an_earlier_retained_attempt_keeps_both(
        self, scenario: Scenario
    ) -> None:
        scenario.command("evaluator-fails")
        earlier = scenario.attempts()
        _killed_baseline(scenario, "attempt-002")

        done = scenario.command("ok")

        assert done.exit_code == 0, done.stderr
        attempts = scenario.attempts()
        assert evidence._kept(earlier, attempts)
        assert attempts["baseline/attempt-002"] == {"partial.bin": INTERRUPTED}
        (new_leaf,) = set(attempts) - set(earlier) - {"baseline/attempt-002"}
        assert new_leaf == "baseline/attempt-003"
        ref = _baseline_evidence(scenario)
        assert ref.endswith("baseline/attempt-003/result.bin")
        assert (scenario.plugin.repo / ref).read_bytes() == attempts[new_leaf]["result.bin"]


class TestEachExecutionKeepsItsOwnIdentity:
    def test_a_claimed_execution_with_no_output_is_distinct_and_invents_no_output(
        self, scenario: Scenario
    ) -> None:
        before = caller_state(scenario.plugin)

        failed = scenario.command("no-output")
        retried = scenario.command("ok")

        assert failed.exit_code == evidence.EXIT_HALTED, failed.stdout
        assert retried.exit_code == 0, retried.stderr
        baseline = scenario.run_dir() / "baseline"
        assert (baseline / "attempt-001").is_dir()
        assert list((baseline / "attempt-001").rglob("*")) == []
        assert set(scenario.attempts()) == {"baseline/attempt-002"}
        assert caller_state(scenario.plugin).files == before.files

    def test_a_claim_that_cannot_be_recorded_is_refused_and_leaves_nothing_behind(
        self, scenario: Scenario, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        scenario.run_dir().mkdir(parents=True)
        (scenario.run_dir() / ".clo-claims").symlink_to(elsewhere)

        done = scenario.command("ok")

        assert done.exit_code == evidence.EXIT_REFUSED, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert list(elsewhere.iterdir()) == []
        assert not (scenario.run_dir() / "baseline" / "attempt-001").exists()
        assert scenario.baseline_executions() == []

    def test_the_recorded_evidence_names_the_attempt_that_succeeded(
        self, scenario: Scenario
    ) -> None:
        scenario.command("evaluator-fails")
        scenario.command("drift")

        done = scenario.command("ok")

        assert done.exit_code == 0, done.stderr
        assert _baseline_evidence(scenario).endswith("baseline/attempt-003/result.bin")
