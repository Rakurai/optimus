"""What the adapter is handed for each execution (#105 R5).

The adapter does not infer identity from paths or from Check counters: ``ExecutionConfig`` carries
the original project, the run and experiment identifiers, the stable experiment directory and a
distinct execution identifier. The platform runs in the candidate worktree; the output location is
assigned by Optimus and claimed, exclusively, by the adapter.

Every test goes through a real adapter (``RecordingAdapter``, the built-in CLI adapter plus a
recorder and an exclusive claim) loaded through ``manifest.platform``, against the loopback stub
gateway of ``tests/scripted_run.py`` with synthetic credentials. The recorder reads each field with
``getattr``, so a contract that does not exist yet fails on the assertion naming the missing
attribute and not on a crash inside the run.

No test fixes the format of an identifier or the name of an attempt directory. The refusal, the
failed execution and the repair that the scenario passes through are covered for attempt counting,
output evidence and measured inputs by ``tests/test_execution_attempts.py`` and its neighbours.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.git_ops import add_and_commit
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from tests.fixtures.conversation_adapter import ConversationAdapter
from tests.git_record_support import Plugin, both, delete, seed_plugin, steps, write
from tests.run_start_support import read_cli
from tests.scripted_run import Steps, append_policy, optimize_cli, scripted_run

PLATFORM = "tests.test_adapter_execution_identity:RecordingAdapter"
MISSING = "<attribute missing from ExecutionConfig>"
FIELDS = ("project_dir", "run_id", "experiment_id", "attempt_id", "experiment_dir", "output_dir")
RUN = "run-ident"
EXP = "exp-001"
EXECUTIONS = 3
TODO_NOTE = write("surfaces/note.yaml", "# TODO: tune cfg\n")
REMOVE_NOTE = delete("surfaces/note.yaml")

Call = dict[str, object]
CALLS: list[Call] = []


class RecordingAdapter(ConversationAdapter):
    """Records what each ``run`` was handed, then claims the output location exclusively.

    A claim that finds the location taken is refused and fails the execution: the adapter never
    overwrites earlier output. A successful claim leaves ``claim.txt`` naming the call, so a test
    can see later that the earlier claim is intact.
    """

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        out = config.output_dir
        call: Call = {name: getattr(config, name, MISSING) for name in FIELDS}
        call["root"] = plugin_dir
        call["root_is_worktree"] = (plugin_dir / ".git").is_file()
        call["existed_at_entry"] = out is not None and out.exists()
        call["claimed"] = None
        CALLS.append(call)
        if out is not None:
            try:
                out.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                call["claimed"] = False
                return RunnerOutput(exit_code=1, stderr="output location already claimed")
            (out / "claim.txt").write_text(f"call-{len(CALLS)}")
            call["claimed"] = True
        return super().run(plugin_dir, manifest, config)


def _plugin(base: Path) -> Plugin:
    """A one-iteration plugin on ``RecordingAdapter`` whose Check objects to ``TODO``."""
    plugin = seed_plugin(base, max_iterations=1, max_abandoned=1)
    append_policy(plugin, "  proposer_check_retry_cap: 1\n  repair_attempts_cap: 1\n")
    path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["platform"] = PLATFORM
    path.write_text(json.dumps(manifest, indent=2))
    add_and_commit("select platform", cwd=plugin.repo)
    return plugin


def _path(value: object) -> Path | None:
    return value.resolve() if isinstance(value, Path) else None


class Scenario:
    def __init__(self, plugin: Plugin, calls: list[Call]) -> None:
        self.plugin = plugin
        self.repo = plugin.repo.resolve()
        self.stable = self.repo / "clo" / "output" / RUN
        self.baseline = calls[0]
        self.candidates = calls[1:]
        self.calls = calls


@pytest.fixture(scope="module")
def scenario(tmp_path_factory: pytest.TempPathFactory) -> Scenario:
    """One experiment: a refused candidate, an execution that fails, a corrected execution.

    Three proposing responses and two candidate executions, after the baseline's execution.
    """
    plugin = _plugin(tmp_path_factory.mktemp("identity"))
    script: Steps = {EXP: [both(steps(5), TODO_NOTE), both(REMOVE_NOTE, steps(0)), steps(7)]}
    CALLS.clear()
    with scripted_run(plugin, script):
        done = optimize_cli(plugin, "--run-id", RUN, "--output", "json")
    assert done.exit_code == 0, done.stderr
    return Scenario(plugin, list(CALLS))


class TestTheAdapterIsHandedItsExecutionIdentityDirectly:
    """R5: through a real adapter, across a refusal, a failed execution and its repair."""

    def test_the_baseline_and_both_candidate_executions_reached_the_adapter(
        self, scenario: Scenario
    ) -> None:
        assert len(scenario.calls) == EXECUTIONS

    def test_every_execution_names_the_original_project_and_the_run(
        self, scenario: Scenario
    ) -> None:
        for call in scenario.calls:
            assert _path(call["project_dir"]) == scenario.repo, call["project_dir"]
            assert call["run_id"] == RUN

    def test_the_experiment_keeps_its_identity_across_the_repair_and_the_baseline_is_its_own(
        self, scenario: Scenario
    ) -> None:
        assert [c["experiment_id"] for c in scenario.candidates] == [EXP, EXP]
        assert scenario.baseline["experiment_id"] == "baseline"

    def test_each_execution_of_the_experiment_has_its_own_attempt_identifier(
        self, scenario: Scenario
    ) -> None:
        identifiers = [c["attempt_id"] for c in scenario.calls]

        assert all(isinstance(i, str) and i for i in identifiers), identifiers
        first, second = (c["attempt_id"] for c in scenario.candidates)
        assert first != second

    def test_the_platform_runs_in_a_candidate_worktree_never_in_the_original_project(
        self, scenario: Scenario
    ) -> None:
        for call in scenario.calls:
            assert call["root_is_worktree"] is True
            assert _path(call["root"]) != scenario.repo
        first, second = (_path(c["root"]) for c in scenario.candidates)
        assert first == second
        assert first != _path(scenario.baseline["root"])

    def test_the_stable_experiment_directory_is_given_and_every_output_lies_in_it(
        self, scenario: Scenario
    ) -> None:
        for call in scenario.candidates:
            stable = _path(call["experiment_dir"])
            assert stable == scenario.stable / EXP
            assert stable in (_path(call["output_dir"]) or Path()).parents
        baseline = _path(scenario.baseline["experiment_dir"])
        output = _path(scenario.baseline["output_dir"])
        assert baseline == scenario.stable / "baseline"
        assert output == baseline or baseline in (output or Path()).parents

    def test_each_output_is_unclaimed_when_handed_over_and_the_adapters_claim_succeeds(
        self, scenario: Scenario
    ) -> None:
        assert [c["existed_at_entry"] for c in scenario.calls] == [False, False, False]
        assert [c["claimed"] for c in scenario.calls] == [True, True, True]
        outputs = [_path(c["output_dir"]) for c in scenario.calls]
        assert len(set(outputs)) == EXECUTIONS

    def test_earlier_claims_keep_their_own_contents_after_the_repair(
        self, scenario: Scenario
    ) -> None:
        for number, call in enumerate(scenario.calls, start=1):
            claimed = _path(call["output_dir"])
            assert claimed is not None
            assert (claimed / "claim.txt").read_text() == f"call-{number}"
            assert (claimed / "result.bin").is_file()


class TestStandaloneEvaluationCarriesNoOptimizationIdentity:
    """R5: ``clo evaluate`` is not an optimization run."""

    def test_the_adapter_sees_the_project_and_no_run_experiment_attempt_or_output(
        self, tmp_path: Path
    ) -> None:
        plugin = _plugin(tmp_path)
        CALLS.clear()

        done = read_cli(plugin, "evaluate", "--output", "json")

        assert done.exit_code == 0, done.stderr
        (call,) = CALLS
        assert _path(call["project_dir"]) == plugin.repo.resolve()
        assert _path(call["root"]) == plugin.repo.resolve()
        for name in ("run_id", "experiment_id", "attempt_id", "experiment_dir", "output_dir"):
            assert call[name] is None, name
