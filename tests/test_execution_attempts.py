"""Each real execution is its own attempt with its own output (#105 R1, R2).

Every test runs the real loop and the real Claude Agent SDK CLI against the loopback stub gateway
(``tests/scripted_run.py``; synthetic credentials, egress trap). The plugin's runner and evaluator
come from ``tests/measured_workload.py``: they log every real invocation, so a test counts
executions and sees which output directory each was given, and the runner leaves ``result.bin``
in it with bytes naming the execution (``exp-1``, ``exp-2``). Two executions of one experiment
therefore leave the same filename with different contents. Expected scores come from the formula
in ``tests/git_record_support.py``.

The tests fix no directory naming below ``clo/output/<run>/<experiment>``: an attempt's output is
whatever the runner was handed, and the recorded reference must lead to exactly that directory.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from clo.core.git_ops import add_and_commit, get_experiment_log
from clo.models.abandon_envelope import RepairBurnoutPayload
from clo.models.experiment import ExperimentRecord
from tests.git_record_support import (
    SEVEN_STEPS_SCORE,
    Plugin,
    Script,
    both,
    commit_message,
    delete,
    experiment_branch,
    file_at,
    fresh_clone,
    seed_plugin,
    steps,
    write,
)
from tests.measured_workload import Workload, install
from tests.run_start_support import read_cli
from tests.scripted_run import append_policy, optimize_cli, scripted_run

CONVERSATION = "tests.fixtures.conversation_adapter:ConversationAdapter"
TODO_NOTE = write("surfaces/note.yaml", "# TODO: tune cfg\n")
REMOVE_NOTE = delete("surfaces/note.yaml")
RUN = "run-att"
EXP = "exp-001"


def _plugin(base: Path, *, check_cap: int, repair_cap: int) -> tuple[Plugin, Workload]:
    """A one-iteration plugin on the platform whose Check objects to ``TODO`` in the diff."""
    plugin = seed_plugin(base, max_iterations=1, max_abandoned=1)
    append_policy(
        plugin,
        f"  proposer_check_retry_cap: {check_cap}\n  repair_attempts_cap: {repair_cap}\n",
    )
    path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["platform"] = CONVERSATION
    path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("select platform", cwd=plugin.repo)
    return plugin, install(plugin, base / "ledger.log")


def _optimize(plugin: Plugin, script: Script) -> list[str]:
    """Run ``clo optimize`` on the script and return the turn kinds of the experiment."""
    with scripted_run(plugin, script) as run:
        done = optimize_cli(plugin, "--run-id", RUN, "--output", "json")
        assert done.exit_code == 0, done.stderr
        return run.kinds(EXP)


def _only_record(plugin: Plugin) -> ExperimentRecord:
    (record,) = get_experiment_log(experiment_branch(RUN), cwd=plugin.repo)
    return record


def _stable_dir(plugin: Plugin) -> Path:
    return (plugin.repo / "clo" / "output" / RUN / EXP).resolve()


def _bytes_of(output_dir: Path) -> bytes:
    return (output_dir / "result.bin").read_bytes()


@dataclass
class Repaired:
    plugin: Plugin
    workload: Workload
    record: ExperimentRecord
    kinds: list[str]


@pytest.fixture(scope="module")
def repaired(tmp_path_factory: pytest.TempPathFactory) -> Repaired:
    """One experiment: a refused candidate, an execution that fails, then a corrected execution.

    Three proposing responses, two real executions, one refusal between the opening and the
    first execution that consumes none.
    """
    plugin, workload = _plugin(tmp_path_factory.mktemp("repaired"), check_cap=1, repair_cap=1)
    script = {EXP: [both(steps(5), TODO_NOTE), both(REMOVE_NOTE, steps(0)), steps(7)]}
    kinds = _optimize(plugin, script)
    return Repaired(plugin, workload, _only_record(plugin), kinds)


class TestEachExecutionKeepsItsOwnOutputAndTheResultNamesTheOneThatScored:
    """R1, R2."""

    def test_a_refusal_consumes_no_execution_and_the_run_keeps_one_identity(
        self, repaired: Repaired
    ) -> None:
        assert repaired.kinds == ["opening", "check", "repair", "evaluation"]
        assert [r["n"] for r in repaired.workload.executions()] == [1, 2]
        assert (repaired.record.run_id, repaired.record.experiment_id) == (RUN, EXP)
        assert repaired.record.primary_after == SEVEN_STEPS_SCORE

    def test_the_two_executions_wrote_distinct_directories_inside_the_stable_one(
        self, repaired: Repaired
    ) -> None:
        first, second = repaired.workload.output_dirs()

        assert first != second
        stable = _stable_dir(repaired.plugin)
        assert stable in first.parents
        assert stable in second.parents

    def test_the_failed_attempts_output_is_kept_beside_the_final_one(
        self, repaired: Repaired
    ) -> None:
        first, second = repaired.workload.output_dirs()

        assert _bytes_of(first) == b"exp-1"
        assert _bytes_of(second) == b"exp-2"

    def test_the_record_and_its_git_trailer_name_the_attempt_that_supplied_the_score(
        self, repaired: Repaired
    ) -> None:
        first, second = repaired.workload.output_dirs()
        record = repaired.record
        named = (repaired.plugin.repo / "clo" / "output" / record.output_subpath).resolve()

        assert record.output_subpath.startswith(f"{RUN}/{EXP}")
        assert named != first
        assert named == second
        message = commit_message(repaired.plugin, record.commit_sha)
        assert f"CLO-Output-Dir: {record.output_subpath}" in message.splitlines()

    def test_the_baseline_keeps_its_own_entry_beside_the_experiment(
        self, repaired: Repaired
    ) -> None:
        baseline = (repaired.plugin.repo / "clo" / "output" / RUN / "baseline").resolve()

        assert _bytes_of(baseline) == b"baseline-1"
        assert baseline not in repaired.workload.output_dirs()

    def test_the_commit_holds_the_sampler_the_final_execution_actually_read(
        self, repaired: Repaired
    ) -> None:
        _, second = repaired.workload.executions()

        committed = file_at(repaired.plugin, repaired.record.commit_sha, "surfaces/sampler.yaml")
        assert second["sampler"] == committed + "\n"
        assert "TODO" not in file_at(
            repaired.plugin, repaired.record.commit_sha, "surfaces/sampler.yaml"
        )

    def test_a_fresh_clone_keeps_the_reference_though_it_has_none_of_the_files(
        self, repaired: Repaired, tmp_path: Path
    ) -> None:
        clone = fresh_clone(repaired.plugin, tmp_path / "scratch")

        done = read_cli(repaired.plugin, "history", "--run", RUN, "-o", "json", cwd=clone)

        assert done.exit_code == 0, done.stderr
        (listed,) = json.loads(done.stdout)
        assert listed["output_subpath"] == repaired.record.output_subpath
        assert not (clone / "clo" / "output").exists()


class TestARefusalConsumesNoAttemptAndARepairConsumesOne:
    """R1: the attempt a result names depends on how many executions came before it, not on how
    many times the Check refused. The straight run's reference is the first attempt's; a refusal
    ahead of the same execution leaves it unchanged; a failed execution ahead of it moves it."""

    def _reference(self, base: Path, script: Script) -> str:
        plugin, _ = _plugin(base, check_cap=1, repair_cap=1)
        _optimize(plugin, script)
        return _only_record(plugin).output_subpath

    def test_only_a_real_earlier_execution_changes_which_attempt_a_result_names(
        self, tmp_path: Path
    ) -> None:
        straight = self._reference(tmp_path / "straight", {EXP: [steps(7)]})
        refused = self._reference(
            tmp_path / "refused", {EXP: [both(steps(5), TODO_NOTE), both(REMOVE_NOTE, steps(7))]}
        )
        failed_first = self._reference(tmp_path / "failed", {EXP: [steps(0), steps(7)]})

        assert refused == straight
        assert failed_first != straight


class TestExecutionsAreBoundedByOnePlusTheRepairAllowance:
    """R1: with a repair allowance of 1 the platform runs at most twice, however many times the
    Check refuses in between, and both executions' evidence stays."""

    def test_a_refusal_between_two_failing_executions_leaves_exactly_two(
        self, tmp_path: Path
    ) -> None:
        plugin, workload = _plugin(tmp_path / "p", check_cap=1, repair_cap=1)
        script = {EXP: [steps(0), both(steps(5), TODO_NOTE), both(REMOVE_NOTE, steps(0))]}

        kinds = _optimize(plugin, script)

        assert kinds == ["opening", "repair", "check"]
        assert [r["n"] for r in workload.executions()] == [1, 2]
        first, second = workload.output_dirs()
        assert first != second
        assert (_bytes_of(first), _bytes_of(second)) == (b"exp-1", b"exp-2")
        record = _only_record(plugin)
        assert (record.outcome, record.abandon_reason) == ("abandoned", "repair_burnout")
        assert isinstance(record.abandon_envelope, RepairBurnoutPayload)
        assert record.abandon_envelope.repair_attempts == 1
