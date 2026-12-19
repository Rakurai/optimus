"""A real experiment through the platform contract (#108 revision 2; R1, R2, R3).

Every test drives ``clo optimize`` on the scripted conversation (``tests/scripted_run.py``) over
the recording plugin of ``tests/platform_support.py``, so what the platform's children received is
read from the children and what the conversation was told is read from its turns.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from clo.core.git_ops import get_experiment_log
from clo.models.experiment import ExperimentRecord
from tests.fixtures.platform_adapter import CountingCheckAdapter
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    SEVEN_STEPS_SCORE,
    Plugin,
    both,
    delete,
    experiment_branch,
    file_at,
    policy_yaml,
    seed_plugin,
    steps,
    tree_files,
    write,
)
from tests.platform_support import (
    AMBIENT_TOKEN,
    DECLARED_SECRET,
    DECLARED_VALUE,
    FORBIDDEN_IN_CHILDREN,
    Execution,
    Executions,
    seed_recording_plugin,
)
from tests.scripted_run import ScriptedRun, Steps, append_policy, optimize_cli, scripted_run

RUN = "run-platform"
STRAY = "plugin/stray.txt"
SELECTED_POLICY_MARKER = "# selected-working-policy-marker"
ADAPTER = "tests.fixtures.platform_adapter:GroupedObjectionsAdapter"


@dataclass
class Experiment:
    plugin: Plugin
    executions: Executions
    run: ScriptedRun
    record: ExperimentRecord

    def candidate_runs(self) -> list[Execution]:
        return self.executions.runners(within="-exp-001")


@pytest.fixture(scope="class")
def experiment(tmp_path_factory: pytest.TempPathFactory) -> Experiment:
    """One experiment that is corrected, repaired, corrected again and then measured.

    The first candidate has a file outside the surface (a Check rejection); the corrected one
    fails in the runner (a repair); the repaired one has the stray file again (a second rejection
    after a repair); the last passes. Check allows one retry per round, so the second rejection
    is only survivable when the count restarts after the repair.
    """
    root = tmp_path_factory.mktemp("experiment")
    plugin, executions = seed_recording_plugin(root / "p", max_iterations=1)
    selected = root / "selected-policy.yaml"
    selected.write_text(
        policy_yaml(1) + "  check_retry_cap: 1\n" + SELECTED_POLICY_MARKER + "\n"
    )
    script = {
        "exp-001": [
            write(STRAY, "outside the surface\n"),
            both(steps(0), delete(STRAY)),
            both(steps(7), write(STRAY, "outside the surface\n")),
            delete(STRAY),
        ]
    }
    env = {DECLARED_SECRET: DECLARED_VALUE, AMBIENT_TOKEN: "ambient-credential"}
    with scripted_run(plugin, script, env=env) as run:
        done = optimize_cli(plugin, "--run-id", RUN, "--policy", str(selected), "--output", "json")
        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch(RUN), cwd=plugin.repo)
    return Experiment(plugin, executions, run, record)


class TestACandidateRunsOnlyOnceItsCheckPasses:
    def test_each_rejection_costs_no_platform_run_and_the_retry_count_restarts_after_a_repair(
        self, experiment: Experiment
    ) -> None:
        assert experiment.run.kinds("exp-001") == [
            "opening",
            "check",
            "repair",
            "check",
            "evaluation",
        ]
        assert [e.steps for e in experiment.candidate_runs()] == [0, 7]
        assert experiment.record.primary_after == SEVEN_STEPS_SCORE


class TestChildrenReceiveOnlyWhatTheyNeed:
    def test_every_child_sees_neither_the_optimizer_credential_nor_an_ambient_one(
        self, experiment: Experiment
    ) -> None:
        children = experiment.executions.all()

        assert [c.role for c in children].count("evaluator") == 1
        for child in children:
            assert "PATH" in child.env
            assert FORBIDDEN_IN_CHILDREN.isdisjoint(child.env), child.role


class TestTheSelectedWorkingPolicyReachesEveryExecution:
    def test_both_candidate_runs_read_the_policy_supplied_with_the_command(
        self, experiment: Experiment
    ) -> None:
        for runner in experiment.executions.runners():
            assert SELECTED_POLICY_MARKER in (runner.policy or ""), runner.plugin_dir.name


class TestTheIndependentCheckEnforcesTheNarrowedSurface:
    """The permission rules deny a write to an entry the policy excludes. A change that gets past
    them (here, made in the stub's own process, like the stray-file case of the loop tests) must
    still fail the Check, which uses the same effective surface."""

    def test_a_change_to_a_policy_excluded_entry_is_sent_back_and_never_measured(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        manifest_path = plugin.repo / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["surface"] = [
            {"id": "sampler", "kind": "yaml_config", "path": "surfaces/sampler.yaml"},
            {"id": "extra", "kind": "yaml_config", "path": "surfaces/extra.yaml"},
        ]
        manifest_path.write_text(json.dumps(manifest, indent=2))
        add_and_commit("two surface entries", cwd=plugin.repo)
        append_policy(plugin, "surface_constraints:\n  allowed_ids:\n    - sampler\n")
        script = {
            "exp-001": [
                both(steps(7), write("surfaces/extra.yaml", "lora: other\n")),
                write("surfaces/extra.yaml", "lora: none\n"),
            ]
        }

        with scripted_run(plugin, script) as run:
            done = optimize_cli(plugin, "--run-id", "run-narrow", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert run.kinds("exp-001") == ["opening", "check", "evaluation"]
        assert "surfaces/extra.yaml" in run.turns_of("exp-001")[1].text
        (record,) = get_experiment_log(experiment_branch("run-narrow"), cwd=plugin.repo)
        assert record.primary_after is not None
        assert file_at(plugin, record.commit_sha, "surfaces/extra.yaml") == "lora: none"
        assert "surfaces/extra.yaml" in tree_files(plugin, record.commit_sha)


def _use_platform(plugin: Plugin, adapter: str) -> None:
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = adapter
    manifest_path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("explicit platform", cwd=plugin.repo)


class TestAnUnchangedCandidateIsNeverCheckedByThePlatformOrRun:
    def test_it_is_sent_back_within_the_cap_and_abandoned_without_reaching_either(
        self, tmp_path: Path
    ) -> None:
        plugin, executions = seed_recording_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
        _use_platform(plugin, "tests.fixtures.platform_adapter:CountingCheckAdapter")
        append_policy(plugin, "  check_retry_cap: 1\n")
        CountingCheckAdapter.checked.clear()

        with scripted_run(
            plugin, {"exp-001": [lambda _wt: None]}, env={DECLARED_SECRET: DECLARED_VALUE}
        ) as run:
            done = optimize_cli(plugin, "--run-id", "run-same", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert run.kinds("exp-001") == ["opening", "check"]
        assert "changes nothing" in run.turns_of("exp-001")[1].text
        (record,) = get_experiment_log(experiment_branch("run-same"), cwd=plugin.repo)
        assert (record.outcome, record.abandon_reason, record.abandon_attempts) == (
            "abandoned",
            "check_burnout",
            2,
        )
        assert (record.check_retries, record.repairs) == (1, 0)
        assert CountingCheckAdapter.checked == []
        assert executions.all() == []


SAMPLER = "surfaces/sampler.yaml"


def _no_edit(_wt: Path) -> None:
    """A repair reply that leaves the candidate exactly as the failed execution had it."""


def _leaves(plugin: Plugin, run_id: str) -> list[str]:
    experiment_dir = plugin.repo / "clo" / "output" / run_id / "exp-001"
    return sorted(p.name for p in experiment_dir.iterdir()) if experiment_dir.exists() else []


class TestARepairThatChangesNothingSpendsNoExecution:
    """#146 R1: the candidate a repair leaves identical to the immediately failed execution is not
    run again, and every repair turn that was actually spent still counts."""

    def test_an_unchanged_reply_is_answered_again_and_the_corrected_candidate_runs_once(
        self, tmp_path: Path
    ) -> None:
        plugin, executions = seed_recording_plugin(tmp_path / "p", max_iterations=1)
        script: Steps = {"exp-001": [steps(0), _no_edit, steps(7)]}

        with scripted_run(plugin, script, env={DECLARED_SECRET: DECLARED_VALUE}) as run:
            done = optimize_cli(plugin, "--run-id", "run-twice", "--output", "json")

        assert done.exit_code == 0, done.stderr
        assert run.kinds("exp-001") == ["opening", "repair", "repair", "evaluation"]
        assert "sampler steps must be positive" in run.turns_of("exp-001")[2].text
        assert [e.steps for e in executions.runners(within="-exp-001")] == [0, 7]
        run_id = json.loads(done.stdout)["run_id"]
        assert _leaves(plugin, run_id) == ["attempt-001", "attempt-002"]
        (record,) = get_experiment_log(experiment_branch("run-twice"), cwd=plugin.repo)
        assert (record.outcome, record.primary_after) == ("measured", SEVEN_STEPS_SCORE)
        assert (record.check_retries, record.repairs) == (0, 2)


