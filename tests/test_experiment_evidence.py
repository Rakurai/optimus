"""A halted experiment keeps its output, and the same run can finish it (#179; criteria 1-3).

Every test drives ``clo optimize`` on the scripted conversation against a seeded plugin whose
runner and evaluator take their behavior from a mode file the test rewrites between commands.
The baseline is always measured normally; the mode applies to experiments only. Each command
repeats the same run id on the same committed inputs, which is how an operator resumes. The runner
logs the SHA-256 of every file it wrote, so retained bytes are compared with what the platform
produced and not with what the product reports. Nothing here fixes how an attempt directory is
named: attempts are the directories under ``clo/output/<run>/exp-001/`` that hold ``partial.bin``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.git_ops import get_experiment_log
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    BASELINE_SCORE,
    SEVEN_STEPS_SCORE,
    Edit,
    Plugin,
    branch_commits,
    caller_state,
    commit_message,
    experiment_branch,
    git,
    interrupt,
    policy_yaml,
    seed_plugin,
    steps,
)
from tests.run_start_support import optimize_cli, read_cli, run_branches, stderr_error

MODE_ENV = "EXPERIMENT_EVIDENCE_MODE_FILE"
RUN = "run-evidence"
EXPERIMENT = "exp-001"
EXIT_REFUSED = 1
EXIT_HALTED = 2
EXIT_INTERRUPTED = 130
FOREIGN = b"somebody else's output"
STANDALONE = b"standalone media"

ATTEMPT_FILES = {"partial.bin", "result.bin", "frames/001.bin"}

RUNNER = '''\
import argparse, hashlib, json, os, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
mode = Path(__MODE__).read_text().strip()
root = Path(args.plugin_dir)
experiment = not root.name.endswith("-baseline")
steps = 0
for line in (root / "surfaces" / "sampler.yaml").read_text().splitlines():
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
Path(args.trace_dir).mkdir(parents=True, exist_ok=True)
out = Path(args.output_dir)
(out / "frames").mkdir(parents=True, exist_ok=True)
digests = {}
for rel, size in (("frames/001.bin", 2048), ("partial.bin", 4096), ("result.bin", 4096)):
    data = os.urandom(size)
    (out / rel).write_bytes(data)
    digests[rel] = hashlib.sha256(data).hexdigest()
if experiment and mode == "drift":
    (root / "surfaces" / "lora.yaml").write_text("rank: 8\\n")
entry = {"plugin": root.name, "mode": mode, "leaf": out.name, "digests": digests}
with open(__RUNS__, "a") as fh:
    fh.write(json.dumps(entry) + "\\n")
if steps <= 0:
    print("sampler steps must be positive", file=sys.stderr)
    sys.exit(1)
print(json.dumps({"evidence": "clo/output/" + str(out / "result.bin").split("/clo/output/", 1)[1]}))
'''

EVALUATOR = '''\
import argparse, json, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
args = p.parse_args()
mode = Path(__MODE__).read_text().strip()
root = Path(args.plugin_dir)
runner = json.loads(sys.stdin.read())
if mode == "evaluator-fails" and not root.name.endswith("-baseline"):
    sys.exit(1)
steps = 0
for line in (root / "surfaces" / "sampler.yaml").read_text().splitlines():
    if line.startswith("steps:"):
        steps = int(line.split(":")[1])
extra = (root / "surfaces" / "extra.yaml").exists()
score = round(max(0.0, 1 - steps / 40) + (0.05 if extra else 0), 4)
print(json.dumps({"aggregate_metrics": {"score": score}, "evidence_ref": runner["evidence"]}))
'''

Attempts = dict[str, dict[str, bytes]]
"""Each attempt's directory (relative to the run's output) with its files (relative to it)."""


@dataclass
class Scenario:
    plugin: Plugin
    mode_file: Path
    runs_log: Path

    def command(
        self, mode: str, *edits: Edit, after_evaluation: Edit | None = None
    ) -> Result:
        self.mode_file.write_text(mode)
        return optimize_cli(
            self.plugin,
            {EXPERIMENT: list(edits)},
            "--run-id",
            RUN,
            "--output",
            "json",
            after_evaluation=after_evaluation,
        )

    def run_dir(self) -> Path:
        return self.plugin.repo / "clo" / "output" / RUN

    def executions(self, *, baseline: bool = False) -> list[dict[str, object]]:
        if not self.runs_log.exists():
            return []
        entries = [json.loads(line) for line in self.runs_log.read_text().splitlines()]
        return [e for e in entries if str(e["plugin"]).endswith("-baseline") == baseline]

    def modes(self) -> list[object]:
        return [e["mode"] for e in self.executions()]

    def attempts(self) -> Attempts:
        run_dir = self.run_dir()
        experiment = run_dir / EXPERIMENT
        found: Attempts = {}
        for marker in sorted(experiment.rglob("partial.bin")) if experiment.is_dir() else []:
            leaf = marker.parent
            found[leaf.relative_to(run_dir).as_posix()] = {
                p.relative_to(leaf).as_posix(): p.read_bytes()
                for p in sorted(leaf.rglob("*"))
                if p.is_file()
            }
        return found

    def worktrees(self) -> list[Path]:
        return list((self.plugin.repo / ".clo-worktrees").glob("*"))


@pytest.fixture
def scenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scenario:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1, max_abandoned=1)
    mode_file = tmp_path / "mode.txt"
    runs_log = tmp_path / "runs.jsonl"
    mode_file.write_text("ok")
    clo = plugin.repo / "clo"
    for name, source in (("runner.py", RUNNER), ("evaluator.py", EVALUATOR)):
        (clo / name).write_text(
            source.replace("__MODE__", repr(str(mode_file))).replace("__RUNS__", repr(str(runs_log)))
        )
    add_and_commit("modal runner and evaluator", cwd=plugin.repo)
    monkeypatch.setenv(MODE_ENV, str(mode_file))
    return Scenario(plugin, mode_file, runs_log)


def _digests(files: dict[str, bytes]) -> dict[str, str]:
    return {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}


def _kept(before: Attempts, after: Attempts) -> bool:
    return all(after.get(leaf) == files for leaf, files in before.items())


def _evidence_refs(message: str) -> list[str]:
    return [
        line.removeprefix("CLO-Evidence: ")
        for line in message.splitlines()
        if line.startswith("CLO-Evidence: ")
    ]


def _experiment_commits(scenario: Scenario) -> list[str]:
    return [
        commit_message(scenario.plugin, sha)
        for sha in branch_commits(scenario.plugin, experiment_branch(RUN))
        if f"CLO-Experiment: {EXPERIMENT}" in commit_message(scenario.plugin, sha)
    ]


def _assert_retained_as_produced(scenario: Scenario) -> Attempts:
    """Every attempt the platform executed is retained with exactly the bytes it wrote."""
    retained = scenario.attempts()
    ran = scenario.executions()
    assert len(retained) == len(ran), "the halted experiment's output was not retained"
    for entry in ran:
        (leaf,) = [name for name in retained if name.endswith(f"/{entry['leaf']}")]
        assert set(retained[leaf]) == ATTEMPT_FILES
        assert _digests(retained[leaf]) == entry["digests"]
    return retained


def _halt_with_one_attempt(scenario: Scenario) -> Attempts:
    done = scenario.command("evaluator-fails", steps(7))
    assert done.exit_code == EXIT_HALTED, done.stdout
    retained = scenario.attempts()
    assert len(retained) == 1, "the halted experiment's output was not retained"
    return retained


class TestAHaltedExperimentKeepsWhatThePlatformProduced:
    """Criteria 1 and 2."""

    @pytest.mark.parametrize(
        ("mode", "code", "edits"),
        [
            ("evaluator-fails", "infrastructure_halt", (steps(0), steps(7))),
            ("drift", "integrity_halt", (steps(7),)),
        ],
        ids=["evaluator failure after a repair", "surface change"],
    )
    def test_every_attempt_survives_with_its_exact_bytes_and_the_halt_is_unchanged(
        self, scenario: Scenario, mode: str, code: str, edits: tuple[Edit, ...]
    ) -> None:
        before = caller_state(scenario.plugin)

        done = scenario.command(mode, *edits)

        assert done.exit_code == EXIT_HALTED, done.stdout
        assert stderr_error(done)["code"] == code
        assert len(scenario.executions()) == len(edits)
        _assert_retained_as_produced(scenario)
        assert scenario.worktrees() == []
        assert run_branches(scenario.plugin) == [experiment_branch(RUN)]
        assert get_experiment_log(experiment_branch(RUN), cwd=scenario.plugin.repo) == []
        assert len(scenario.executions(baseline=True)) == 1
        assert caller_state(scenario.plugin) == before

    def test_reading_the_run_afterwards_executes_and_changes_nothing(
        self, scenario: Scenario
    ) -> None:
        retained = _halt_with_one_attempt(scenario)
        runs = scenario.executions()

        history = read_cli(scenario.plugin, "history", "--run", RUN, "-o", "json")

        assert history.exit_code == 0, history.stderr
        assert scenario.executions() == runs
        assert scenario.attempts() == retained
        assert scenario.worktrees() == []

    def test_earlier_recorded_evidence_and_the_baseline_stay_intact(
        self, scenario: Scenario
    ) -> None:
        scenario.command("ok", steps(7))
        recorded = git("rev-parse", experiment_branch(RUN), cwd=scenario.plugin.repo)
        first_leaf = scenario.attempts()
        (scenario.plugin.repo / "clo" / "policy.yaml").write_text(policy_yaml(2))
        add_and_commit("allow two iterations", cwd=scenario.plugin.repo)

        scenario.mode_file.write_text("evaluator-fails")
        done = optimize_cli(
            scenario.plugin,
            {"exp-002": [steps(5)]},
            "--run-id",
            RUN,
            "--output",
            "json",
        )

        assert done.exit_code == EXIT_HALTED, done.stdout
        assert git("rev-parse", experiment_branch(RUN), cwd=scenario.plugin.repo) == recorded
        assert _kept(first_leaf, scenario.attempts())
        halted = scenario.run_dir() / "exp-002"
        assert list(halted.rglob("partial.bin")), "the halted experiment's output was lost"
        (first,) = get_experiment_log(experiment_branch(RUN), cwd=scenario.plugin.repo)
        assert (first.experiment_id, first.primary_after) == (EXPERIMENT, SEVEN_STEPS_SCORE)


class TestTheSameExperimentCanBeFinishedUnderTheSameRun:
    """Criterion 3."""

    def test_failures_then_success_keep_every_attempt_and_the_measurement_cites_the_success(
        self, scenario: Scenario
    ) -> None:
        repo = scenario.plugin.repo
        before = caller_state(scenario.plugin)

        first = scenario.command("evaluator-fails", steps(0), steps(7))
        after_first = scenario.attempts()
        executed_first = len(scenario.executions())
        second = scenario.command("drift", steps(7))
        after_second = scenario.attempts()
        third = scenario.command("ok", steps(7))
        after_third = scenario.attempts()

        assert (first.exit_code, second.exit_code, third.exit_code) == (
            EXIT_HALTED,
            EXIT_HALTED,
            0,
        ), third.stderr
        assert len(after_first) == executed_first
        assert _kept(after_first, after_second)
        assert len(after_second) == len(after_first) + 1
        assert _kept(after_second, after_third)
        assert len(after_third) == len(after_second) + 1
        assert scenario.modes() == ["evaluator-fails", "evaluator-fails", "drift", "ok"]
        assert sorted(str(_digests(f)) for f in after_third.values()) == sorted(
            str(e["digests"]) for e in scenario.executions()
        )
        (new_leaf,) = set(after_third) - set(after_second)
        (record,) = get_experiment_log(experiment_branch(RUN), cwd=repo)
        assert (record.experiment_id, record.primary_before, record.primary_after) == (
            EXPERIMENT,
            BASELINE_SCORE,
            SEVEN_STEPS_SCORE,
        )
        assert record.output_subpath == f"{RUN}/{new_leaf}"
        (message,) = _experiment_commits(scenario)
        (ref,) = _evidence_refs(message)
        assert (repo / ref).read_bytes() == after_third[new_leaf]["result.bin"]
        assert str(repo) not in message
        assert len(scenario.executions(baseline=True)) == 1
        assert caller_state(scenario.plugin).files == before.files
        assert scenario.worktrees() == []

    def test_a_retry_that_is_interrupted_keeps_the_earlier_attempts_and_a_later_retry_succeeds(
        self, scenario: Scenario
    ) -> None:
        halted = _halt_with_one_attempt(scenario)

        interrupted = scenario.command("ok", steps(7), after_evaluation=interrupt)
        after_interrupt = scenario.attempts()
        retried = scenario.command("ok", steps(7))
        after_success = scenario.attempts()

        assert interrupted.exit_code == EXIT_INTERRUPTED, interrupted.stderr
        assert _kept(halted, after_interrupt)
        assert retried.exit_code == 0, retried.stderr
        assert _kept(after_interrupt, after_success)
        assert _kept(halted, after_success)
        (new_leaf,) = set(after_success) - set(after_interrupt)
        (ref,) = _evidence_refs(_experiment_commits(scenario)[0])
        assert (scenario.plugin.repo / ref).read_bytes() == after_success[new_leaf]["result.bin"]

    def test_an_orphaned_checkout_of_the_experiment_does_not_cost_the_retained_attempts(
        self, scenario: Scenario
    ) -> None:
        halted = _halt_with_one_attempt(scenario)
        orphan = scenario.plugin.repo / ".clo-worktrees" / f"wt-{RUN}-{EXPERIMENT}"
        orphan.parent.mkdir(exist_ok=True)
        git("worktree", "add", "--detach", str(orphan), experiment_branch(RUN), cwd=scenario.plugin.repo)

        done = scenario.command("ok", steps(7))

        assert done.exit_code == 0, done.stderr
        assert not orphan.exists()
        after = scenario.attempts()
        assert _kept(halted, after)
        (new_leaf,) = set(after) - set(halted)
        (ref,) = _evidence_refs(_experiment_commits(scenario)[0])
        assert (scenario.plugin.repo / ref).read_bytes() == after[new_leaf]["result.bin"]

    def test_the_repair_limit_applies_to_the_resumed_conversation_and_keeps_earlier_attempts(
        self, scenario: Scenario
    ) -> None:
        (scenario.plugin.repo / "clo" / "policy.yaml").write_text(
            policy_yaml(1, max_abandoned=1) + "  repair_attempts_cap: 1\n"
        )
        add_and_commit("repair cap of one", cwd=scenario.plugin.repo)
        halted = _halt_with_one_attempt(scenario)

        done = scenario.command("ok", steps(0), steps(-1))

        assert done.exit_code == 0, done.stderr
        assert _kept(halted, scenario.attempts())
        assert len(scenario.executions()) == 1 + 2
        (record,) = get_experiment_log(experiment_branch(RUN), cwd=scenario.plugin.repo)
        assert (record.experiment_id, record.outcome) == (EXPERIMENT, "abandoned")
        assert record.repairs == 1


class TestForeignOutputIsNeverTouched:
    """Criterion 3: a leaf this producer did not create authorizes nothing."""

    def test_a_foreign_leaf_where_the_retry_would_go_refuses_and_keeps_everything(
        self, scenario: Scenario
    ) -> None:
        halted = _halt_with_one_attempt(scenario)
        experiment = scenario.run_dir() / EXPERIMENT
        foreign = experiment / "attempt-002"
        foreign.mkdir()
        (foreign / "foreign.bin").write_bytes(FOREIGN)
        standalone = experiment / "standalone.bin"
        standalone.write_bytes(STANDALONE)

        done = scenario.command("ok", steps(7))

        assert done.exit_code == EXIT_REFUSED, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert (foreign / "foreign.bin").read_bytes() == FOREIGN
        assert standalone.read_bytes() == STANDALONE
        assert not (experiment / "attempt-003").exists()
        assert _kept(halted, scenario.attempts())
        assert scenario.modes() == ["evaluator-fails"]
        assert get_experiment_log(experiment_branch(RUN), cwd=scenario.plugin.repo) == []
        assert scenario.worktrees() == []
