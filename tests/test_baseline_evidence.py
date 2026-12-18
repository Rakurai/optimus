"""A halted baseline keeps its output, and the same run id can be retried (#161; criteria 1-4).

Every test drives ``clo optimize`` on the scripted conversation against a seeded plugin whose
runner and evaluator take their behavior from a mode file the test rewrites between commands, so
each command repeats the same run id on the same committed inputs. The runner logs the SHA-256 of
every file it wrote, so retained bytes are compared with what the platform produced and not with
what the product reports. Nothing here fixes where under ``clo/output/<run>/baseline/`` an attempt
lives or how it is numbered: attempts are the directories that hold the runner's ``partial.bin``.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest
from click.testing import Result

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from tests.git_helpers import add_and_commit
from tests.git_record_support import (
    Plugin,
    branch_commits,
    caller_state,
    commit_message,
    experiment_branch,
    seed_plugin,
    steps,
)
from tests.run_start_support import optimize_cli, run_branches, stderr_error

MODE_ENV = "BASELINE_EVIDENCE_MODE_FILE"
ADAPTER = "tests.test_baseline_evidence:ModalAdapter"
RUN = "run-evidence"
EXIT_REFUSED = 1
EXIT_HALTED = 2
EXIT_INTERRUPTED = 130
FOREIGN = b"somebody else's output"
STANDALONE = b"standalone media"
OTHER_RUN = b"another run's media"

ATTEMPT_FILES = {"partial.bin", "result.bin", "frames/001.bin"}

RUNNER = '''\
import argparse, hashlib, json, os
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    p.add_argument(a, default=None)
args = p.parse_args()
mode = Path(__MODE__).read_text().strip()
Path(args.trace_dir).mkdir(parents=True, exist_ok=True)
out = Path(args.output_dir)
digests = {}
if mode != "no-output":
    (out / "frames").mkdir(parents=True, exist_ok=True)
    for rel, size in (("frames/001.bin", 2048), ("partial.bin", 4096), ("result.bin", 4096)):
        data = os.urandom(size)
        (out / rel).write_bytes(data)
        digests[rel] = hashlib.sha256(data).hexdigest()
if mode == "drift":
    (Path(args.plugin_dir) / "surfaces" / "lora.yaml").write_text("rank: 8\\n")
entry = {"plugin": Path(args.plugin_dir).name, "mode": mode, "digests": digests}
with open(__RUNS__, "a") as fh:
    fh.write(json.dumps(entry) + "\\n")
print(json.dumps({"evidence": "clo/output/" + str(out / "result.bin").split("/clo/output/", 1)[1]}))
'''

EVALUATOR = '''\
import argparse, json, sys
from pathlib import Path

p = argparse.ArgumentParser()
for a in ("--plugin-dir", "--manifest"):
    p.add_argument(a)
p.parse_args()
mode = Path(__MODE__).read_text().strip()
runner = json.loads(sys.stdin.read())
if mode in ("evaluator-fails", "no-output"):
    sys.exit(1)
print(json.dumps({"aggregate_metrics": {"score": 0.55}, "evidence_ref": runner["evidence"]}))
'''


def _mode() -> str:
    return Path(os.environ[MODE_ENV]).read_text().strip()


class ModalAdapter(CLISubprocessAdapter):
    """The built-in adapter, except in ``foreign-claim`` mode, where another party takes the
    execution's leaf just before the runner claims it, and ``interrupt`` mode, where the operator
    interrupts the evaluation."""

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        if _mode() == "foreign-claim" and config.output_dir is not None:
            config.output_dir.mkdir(parents=True, exist_ok=True)
            (config.output_dir / "foreign.bin").write_bytes(FOREIGN)
        return super().run(plugin_dir, manifest, config)

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        if _mode() == "interrupt":
            raise KeyboardInterrupt
        return super().evaluate(output, plugin_dir, manifest, config)


Attempts = dict[str, dict[str, bytes]]
"""Each attempt's directory (relative to the run's output) with its files (relative to it)."""


@dataclass
class Scenario:
    plugin: Plugin
    mode_file: Path
    runs_log: Path

    def command(self, mode: str, run_id: str = RUN) -> Result:
        self.mode_file.write_text(mode)
        return optimize_cli(
            self.plugin,
            {"exp-001": [steps(7)]},
            "--run-id",
            run_id,
            "--output",
            "json",
        )

    def run_dir(self, run_id: str = RUN) -> Path:
        return self.plugin.repo / "clo" / "output" / run_id

    def baseline_executions(self) -> list[dict[str, object]]:
        if not self.runs_log.exists():
            return []
        entries = [json.loads(line) for line in self.runs_log.read_text().splitlines()]
        return [e for e in entries if str(e["plugin"]).endswith("-baseline")]

    def attempts(self, run_id: str = RUN) -> Attempts:
        run_dir = self.run_dir(run_id)
        baseline = run_dir / "baseline"
        found: Attempts = {}
        for marker in sorted(baseline.rglob("partial.bin")) if baseline.is_dir() else []:
            leaf = marker.parent
            found[leaf.relative_to(run_dir).as_posix()] = {
                p.relative_to(leaf).as_posix(): p.read_bytes()
                for p in sorted(leaf.rglob("*"))
                if p.is_file()
            }
        return found

    def baseline_files(self, run_id: str = RUN) -> list[str]:
        baseline = self.run_dir(run_id) / "baseline"
        return [p.name for p in baseline.rglob("*") if p.is_file()] if baseline.is_dir() else []


@pytest.fixture
def scenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scenario:
    plugin = seed_plugin(tmp_path / "p", max_iterations=1)
    mode_file = tmp_path / "mode.txt"
    runs_log = tmp_path / "runs.jsonl"
    mode_file.write_text("ok")
    clo = plugin.repo / "clo"
    for name, source in (("runner.py", RUNNER), ("evaluator.py", EVALUATOR)):
        (clo / name).write_text(
            source.replace("__MODE__", repr(str(mode_file))).replace("__RUNS__", repr(str(runs_log)))
        )
    manifest_path = clo / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = ADAPTER
    manifest_path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("modal runner, evaluator and platform", cwd=plugin.repo)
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


def _recorded_evidence(scenario: Scenario) -> str:
    history = branch_commits(scenario.plugin, experiment_branch(RUN))
    (baseline,) = [
        sha
        for sha in history
        if "CLO-Baseline: " in commit_message(scenario.plugin, sha)
    ]
    (ref,) = _evidence_refs(commit_message(scenario.plugin, baseline))
    return ref


class TestAHaltedBaselineKeepsWhatTheRunnerProduced:
    """Criteria 1 and 2."""

    @pytest.mark.parametrize(
        ("mode", "code"), [("evaluator-fails", "infrastructure_halt"), ("drift", "integrity_halt")]
    )
    def test_the_output_survives_with_its_exact_bytes_and_layout_and_the_halt_is_unchanged(
        self, scenario: Scenario, mode: str, code: str
    ) -> None:
        before = caller_state(scenario.plugin)

        done = scenario.command(mode)

        assert done.exit_code == EXIT_HALTED, done.stdout
        assert stderr_error(done)["code"] == code
        assert run_branches(scenario.plugin) == []
        assert caller_state(scenario.plugin) == before
        (ran,) = scenario.baseline_executions()
        retained = scenario.attempts()
        assert len(retained) == 1, "the halted attempt's output was not retained"
        (kept,) = retained.values()
        assert set(kept) == ATTEMPT_FILES
        assert _digests(kept) == ran["digests"]

    def test_a_runner_that_produced_nothing_leaves_no_invented_output(
        self, scenario: Scenario
    ) -> None:
        done = scenario.command("no-output")

        assert done.exit_code == EXIT_HALTED, done.stdout
        assert stderr_error(done)["code"] == "infrastructure_halt"
        assert scenario.baseline_files() == []
        assert run_branches(scenario.plugin) == []


class TestTheSameRunIdCanBeRetriedAfterTheCauseIsFixed:
    """Criterion 3."""

    def test_two_failures_then_success_keep_every_attempt_and_only_the_success_is_recorded(
        self, scenario: Scenario
    ) -> None:
        repo = scenario.plugin.repo
        (repo / "clo" / "output" / "other").mkdir(parents=True)
        (repo / "clo" / "output" / "other" / "keep.bin").write_bytes(OTHER_RUN)
        scenario.run_dir().mkdir(parents=True)
        (scenario.run_dir() / "standalone.bin").write_bytes(STANDALONE)
        before = caller_state(scenario.plugin)
        starting = branch_commits(scenario.plugin, "main")

        first = scenario.command("evaluator-fails")
        after_first = scenario.attempts()
        second = scenario.command("drift")
        after_second = scenario.attempts()
        third = scenario.command("ok")
        after_third = scenario.attempts()

        assert (first.exit_code, second.exit_code, third.exit_code) == (EXIT_HALTED, EXIT_HALTED, 0), third.stderr
        assert len(after_first) == 1
        assert _kept(after_first, after_second)
        assert len(after_second) == len(after_first) + 1
        assert _kept(after_second, after_third)
        assert len(after_third) == len(after_second) + 1
        assert [e["mode"] for e in scenario.baseline_executions()] == [
            "evaluator-fails",
            "drift",
            "ok",
        ]
        by_leaf = {leaf: _digests(files) for leaf, files in after_third.items()}
        assert sorted(by_leaf.values(), key=str) == sorted(
            (e["digests"] for e in scenario.baseline_executions()), key=str
        )
        (new_leaf,) = set(after_third) - set(after_second)
        ref = _recorded_evidence(scenario)
        assert (repo / ref).read_bytes() == after_third[new_leaf]["result.bin"]
        assert Path(ref).parent == Path("clo/output") / RUN / new_leaf / Path("result.bin").parent
        history = branch_commits(scenario.plugin, experiment_branch(RUN))
        assert history[: len(starting)] == starting
        messages = [commit_message(scenario.plugin, sha) for sha in history[len(starting) :]]
        assert len([m for m in messages if "CLO-Baseline:" in m]) == 1
        recorded = [r for m in messages for r in _evidence_refs(m)]
        failed = [Path("clo/output") / RUN / leaf for leaf in after_second]
        assert ref in recorded
        assert not [r for r in recorded if any(Path(r).is_relative_to(f) for f in failed)]
        assert (repo / "clo" / "output" / "other" / "keep.bin").read_bytes() == OTHER_RUN
        assert (scenario.run_dir() / "standalone.bin").read_bytes() == STANDALONE
        assert caller_state(scenario.plugin).files == before.files

    def test_a_retry_that_is_interrupted_keeps_the_earlier_attempts_and_a_later_retry_succeeds(
        self, scenario: Scenario
    ) -> None:
        scenario.command("evaluator-fails")
        after_failure = scenario.attempts()

        interrupted = scenario.command("interrupt")
        after_interrupt = scenario.attempts()
        retried = scenario.command("ok")
        after_success = scenario.attempts()

        assert interrupted.exit_code == EXIT_INTERRUPTED, interrupted.stderr
        assert stderr_error(interrupted)["code"] == "interrupted"
        assert len(after_failure) == 1
        assert _kept(after_failure, after_interrupt)
        assert retried.exit_code == 0, retried.stderr
        assert _kept(after_interrupt, after_success)
        assert [e["mode"] for e in scenario.baseline_executions()] == [
            "evaluator-fails",
            "interrupt",
            "ok",
        ]
        (new_leaf,) = set(after_success) - set(after_interrupt)
        assert (scenario.plugin.repo / _recorded_evidence(scenario)).read_bytes() == (
            after_success[new_leaf]["result.bin"]
        )

    def test_a_failed_command_never_resubmits_by_itself(self, scenario: Scenario) -> None:
        scenario.command("evaluator-fails")

        assert [e["mode"] for e in scenario.baseline_executions()] == ["evaluator-fails"]


class TestForeignOutputIsNeverTouched:
    """Criterion 4."""

    def test_a_conflicting_claim_refuses_and_keeps_the_foreign_and_the_earlier_attempts(
        self, scenario: Scenario
    ) -> None:
        scenario.command("evaluator-fails")
        earlier = scenario.attempts()
        assert len(earlier) == 1, "the halted attempt's output was not retained"
        sibling = scenario.run_dir() / "baseline" / "sibling.bin"
        sibling.parent.mkdir(parents=True, exist_ok=True)
        sibling.write_bytes(b"sibling")
        standalone = scenario.run_dir() / "standalone.bin"
        standalone.write_bytes(STANDALONE)

        done = scenario.command("foreign-claim")

        assert done.exit_code == EXIT_REFUSED, done.stdout
        assert stderr_error(done)["code"] == "OUTPUT_CLAIMED"
        assert _kept(earlier, scenario.attempts())
        (foreign,) = (scenario.run_dir() / "baseline").rglob("foreign.bin")
        assert foreign.read_bytes() == FOREIGN
        assert sibling.read_bytes() == b"sibling"
        assert standalone.read_bytes() == STANDALONE
        assert [e["mode"] for e in scenario.baseline_executions()] == ["evaluator-fails"]
        assert run_branches(scenario.plugin) == []
