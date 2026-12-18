"""A real interrupt during the baseline execution records no measurement (#167; criteria 2-5).

The interrupt is a genuine ``SIGINT`` that the scenario adapter raises inside its own evaluation
after the platform has produced a successful result, in a child process this test starts and
nothing else. The child runs the real ``clo optimize`` on the scripted conversation, so the
test reads its exit status, its error output and the Git record, not the product's own account.
Scenario, retained-output and retry helpers come from ``test_baseline_evidence``.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from tests import test_baseline_evidence as evidence
from tests.git_helpers import add_and_commit
from tests.git_record_support import Plugin, caller_state, steps
from tests.run_start_support import run_branches
from tests.scripted_run import optimize_cli, scripted_run

scenario = evidence.scenario
Scenario = evidence.Scenario

ADAPTER = "tests.test_baseline_interruption:SignalAdapter"
SENT_FILE = "gateway-requests.txt"
EXIT_INTERRUPTED = 130


class SignalAdapter(evidence.ModalAdapter):
    """In ``sigint`` mode the operator's interrupt arrives while the evaluation is still running:
    the platform's evaluation succeeds and the signal is raised before the call returns."""

    def evaluate(
        self, output: RunnerOutput, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig
    ) -> EvaluationResult:
        result = super().evaluate(output, plugin_dir, manifest, config)
        if evidence._mode() == "sigint":
            signal.raise_signal(signal.SIGINT)
        return result


@pytest.fixture
def signalled(scenario: Scenario) -> Scenario:
    manifest_path = scenario.plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = ADAPTER
    manifest_path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("signalling platform", cwd=scenario.plugin.repo)
    return scenario


def _child(scenario: Scenario, mode: str) -> subprocess.CompletedProcess[str]:
    """``clo optimize`` for the run in a new process of its own, the only one ever signalled."""
    scenario.mode_file.write_text(mode)
    return subprocess.run(
        [sys.executable, "-m", __name__, str(scenario.plugin.repo), evidence.RUN],
        capture_output=True,
        text=True,
        check=False,
        start_new_session=True,
        env={**os.environ, "PYTHONPATH": os.getcwd()},
    )


def _main(repo: Path, run_id: str) -> None:
    plugin = Plugin(repo, repo.parent / "evaluator-calls.txt")
    with scripted_run(plugin, {"exp-001": [steps(7)]}) as run:
        done = optimize_cli(plugin, "--run-id", run_id, "--output", "json")
        sys.stderr.write(done.stderr)
        (repo.parent / SENT_FILE).write_text(str(len(run.gateway.requests)))
    sys.exit(done.exit_code)


def _error_code(done: subprocess.CompletedProcess[str]) -> str:
    (error,) = [
        json.loads(line)
        for line in done.stderr.splitlines()
        if line.startswith("{") and '"code"' in line
    ]
    return str(error["code"])


class TestAnInterruptDuringTheBaselineRecordsNoMeasurement:
    """Criterion 2 and the interrupt part of criterion 3."""

    def test_control_the_same_child_without_a_signal_records_the_baseline(
        self, signalled: Scenario
    ) -> None:
        done = _child(signalled, "ok")

        assert done.returncode == 0, done.stderr
        assert len(run_branches(signalled.plugin)) == 1

    def test_the_interrupted_attempt_exits_130_and_leaves_no_run_branch_or_conversation(
        self, signalled: Scenario
    ) -> None:
        before = caller_state(signalled.plugin)

        done = _child(signalled, "sigint")

        assert done.returncode == EXIT_INTERRUPTED, done.stderr
        assert _error_code(done) == "interrupted"
        assert run_branches(signalled.plugin) == []
        assert caller_state(signalled.plugin) == before
        assert (signalled.plugin.repo.parent / SENT_FILE).read_text() == "0"
        assert [e["mode"] for e in signalled.baseline_executions()] == ["sigint"]

    def test_earlier_attempts_and_the_interrupted_output_stay_and_an_explicit_retry_succeeds(
        self, signalled: Scenario
    ) -> None:
        assert signalled.command("evaluator-fails").exit_code == evidence.EXIT_HALTED
        after_failure = signalled.attempts()

        interrupted = _child(signalled, "sigint")
        after_interrupt = signalled.attempts()
        branches_after_interrupt = run_branches(signalled.plugin)
        retried = signalled.command("ok")
        after_success = signalled.attempts()

        assert interrupted.returncode == EXIT_INTERRUPTED, interrupted.stderr
        assert branches_after_interrupt == []
        assert len(after_interrupt) == len(after_failure) + 1
        assert evidence._kept(after_failure, after_interrupt)
        assert retried.exit_code == 0, retried.stderr
        assert evidence._kept(after_interrupt, after_success)
        (new_leaf,) = set(after_success) - set(after_interrupt)
        ref = evidence._recorded_evidence(signalled)
        assert (signalled.plugin.repo / ref).read_bytes() == after_success[new_leaf]["result.bin"]
        interrupted_leaf = (set(after_interrupt) - set(after_failure)).pop()
        assert not Path(ref).is_relative_to(Path("clo/output") / evidence.RUN / interrupted_leaf)


if __name__ == "__main__":
    _main(Path(sys.argv[1]), sys.argv[2])
