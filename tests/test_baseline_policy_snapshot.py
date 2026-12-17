"""The baseline runner and the baseline commit see one policy snapshot (slice 92, R1-R3).

The seeded plugin's committed ``clo/policy.yaml`` allows 3 iterations. Three files are told
apart by their bytes and by the iterations they allow:

- committed default: ``max_iterations: 3`` (what the baseline worktree is checked out with);
- dirty working default: ``max_iterations: 2`` and a marker comment (what Git does not hold);
- explicit ``--policy`` file outside the repository: ``max_iterations: 1`` and a marker comment.

The plugin's ``clo/runner.py`` is replaced by the shared runner preceded by a hook that, during
the baseline measurement only, can overwrite a *source* policy file and then records the bytes of
the file it was handed with ``--policy``. Overwriting first means a runner pointed at the source
itself would see the new bytes, and one pointed at a snapshot would not.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.git_ops import get_experiment_log
from tests import measured_workload as wl
from tests.git_record_support import (
    RUNNER,
    Plugin,
    caller_state,
    experiment_branch,
    file_at,
    git,
    seed_plugin,
    steps,
)
from tests.run_start_support import commit_all, optimize_cli

COMMITTED_ITERATIONS = 3
DIRTY_DEFAULT = (
    "# working edit, not committed\n"
    "objective:\n  primary_metric: score\n  direction: maximize\n"
    "stop_conditions:\n  max_iterations: 2\n"
)
EXPLICIT = (
    "# explicit file\n"
    "objective:\n  primary_metric: score\n  direction: maximize\n"
    "stop_conditions:\n  max_iterations: 1\n  max_abandoned_iterations: 5\n"
)
CHANGED_DURING_BASELINE = (
    "# rewritten while the baseline ran\n"
    "objective:\n  primary_metric: score\n  direction: maximize\n"
    "stop_conditions:\n  max_iterations: 9\n"
)

HOOK = """\
import argparse, json
from pathlib import Path

_p = argparse.ArgumentParser()
for _a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    _p.add_argument(_a, default=None)
_seen, _ = _p.parse_known_args()
if "-exp-" not in Path(_seen.plugin_dir).name:
    if @MUTATE_PATH@ is not None:
        Path(@MUTATE_PATH@).write_text(@MUTATE_TEXT@)
    with open(@LOG@, "a") as _fh:
        _fh.write(json.dumps({"policy": Path(_seen.policy).read_text()}) + "\\n")

"""

SCRIPT = {
    "exp-001": [steps(7)],
    "exp-002": [steps(6)],
    "exp-003": [steps(5)],
}


class Seen:
    """The bytes of the policy file the baseline runner was handed."""

    def __init__(self, log: Path) -> None:
        self.log = log

    def policies(self) -> list[str]:
        if not self.log.exists():
            return []
        return [json.loads(ln)["policy"] for ln in self.log.read_text().splitlines()]


def _plugin(tmp_path: Path, mutate: tuple[Path, str] | None = None) -> tuple[Plugin, Seen]:
    """A seeded plugin whose runner records the policy it receives; ``mutate`` rewrites that
    source file during the baseline measurement."""
    plugin = seed_plugin(tmp_path / "p", max_iterations=COMMITTED_ITERATIONS)
    log = tmp_path / "policy-seen.log"
    hook = (
        HOOK.replace("@MUTATE_PATH@", repr(str(mutate[0])) if mutate else "None")
        .replace("@MUTATE_TEXT@", repr(mutate[1]) if mutate else "None")
        .replace("@LOG@", repr(str(log)))
    )
    (plugin.repo / "clo" / "runner.py").write_text(hook + RUNNER)
    commit_all(plugin, "record the policy the runner receives")
    return plugin, Seen(log)


def _baseline_policy(plugin: Plugin, run_id: str) -> str:
    """The ``clo/policy.yaml`` snapshot stored in the run's baseline commit."""
    baseline = git(
        "log", "-1", "--format=%H", "--grep=CLO-Baseline: measured", experiment_branch(run_id),
        cwd=plugin.repo,
    )
    return file_at(plugin, baseline, "clo/policy.yaml") + "\n"


def _experiments(plugin: Plugin, run_id: str) -> list[str]:
    records = get_experiment_log(experiment_branch(run_id), cwd=plugin.repo)
    return [r.experiment_id for r in records]


class TestADirtyDefaultPolicyIsTheOneMeasuredAndRecorded:
    def test_the_runner_and_the_baseline_commit_both_get_the_working_bytes(
        self, tmp_path: Path
    ) -> None:
        plugin, seen = _plugin(tmp_path)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-d")

        assert done.exit_code == 0, done.stderr
        assert seen.policies() == [DIRTY_DEFAULT]
        assert _baseline_policy(plugin, "run-d") == DIRTY_DEFAULT

    def test_the_run_takes_its_criteria_from_the_working_file(self, tmp_path: Path) -> None:
        plugin, _ = _plugin(tmp_path)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-d")

        assert done.exit_code == 0, done.stderr
        assert _experiments(plugin, "run-d") == ["exp-001", "exp-002"]

    def test_the_callers_dirty_file_checkout_and_head_are_left_as_they_were(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)
        before = caller_state(plugin)

        optimize_cli(plugin, SCRIPT, "--run-id", "run-d")

        assert caller_state(plugin) == before
        assert (plugin.repo / "clo" / "policy.yaml").read_text() == DIRTY_DEFAULT
        assert " M clo/policy.yaml" in before.status.splitlines()


class TestAnExplicitPolicyIsTheOneMeasuredAndRecorded:
    def test_the_runner_and_the_baseline_commit_both_get_the_given_bytes(
        self, tmp_path: Path
    ) -> None:
        plugin, seen = _plugin(tmp_path)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)
        explicit = tmp_path / "explicit.yaml"
        explicit.write_text(EXPLICIT)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-e", "--policy", str(explicit))

        assert done.exit_code == 0, done.stderr
        assert seen.policies() == [EXPLICIT]
        assert _baseline_policy(plugin, "run-e") == EXPLICIT
        assert _experiments(plugin, "run-e") == ["exp-001"]

    def test_the_callers_dirty_default_and_the_given_file_are_left_as_they_were(
        self, tmp_path: Path
    ) -> None:
        plugin, _ = _plugin(tmp_path)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)
        explicit = tmp_path / "explicit.yaml"
        explicit.write_text(EXPLICIT)
        before = caller_state(plugin)

        optimize_cli(plugin, SCRIPT, "--run-id", "run-e", "--policy", str(explicit))

        assert caller_state(plugin) == before
        assert explicit.read_text() == EXPLICIT


class TestTheSourceChangingDuringTheBaselineChangesNothingRecorded:
    """The runner overwrites the source file, then reads the file it was handed. Both the
    runner and the baseline commit must still have the bytes the run started with."""

    def test_a_dirty_default_rewritten_during_the_baseline(self, tmp_path: Path) -> None:
        source = tmp_path / "p" / "plugin-repo" / "clo" / "policy.yaml"
        plugin, seen = _plugin(tmp_path, mutate=(source, CHANGED_DURING_BASELINE))
        source.write_text(DIRTY_DEFAULT)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-m")

        assert done.exit_code == 0, done.stderr
        assert seen.policies() == [DIRTY_DEFAULT]
        assert _baseline_policy(plugin, "run-m") == DIRTY_DEFAULT
        assert _experiments(plugin, "run-m") == ["exp-001", "exp-002"]
        assert source.read_text() == CHANGED_DURING_BASELINE

    def test_an_explicit_file_rewritten_during_the_baseline(self, tmp_path: Path) -> None:
        explicit = tmp_path / "explicit.yaml"
        plugin, seen = _plugin(tmp_path, mutate=(explicit, CHANGED_DURING_BASELINE))
        explicit.write_text(EXPLICIT)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-x", "--policy", str(explicit))

        assert done.exit_code == 0, done.stderr
        assert seen.policies() == [EXPLICIT]
        assert _baseline_policy(plugin, "run-x") == EXPLICIT
        assert _experiments(plugin, "run-x") == ["exp-001"]
        assert explicit.read_text() == CHANGED_DURING_BASELINE

    @pytest.mark.parametrize("kind", ["dirty-default", "explicit"])
    def test_the_snapshot_leaves_nothing_in_the_checkout_or_the_worktree_directory(
        self, tmp_path: Path, kind: str
    ) -> None:
        explicit = tmp_path / "explicit.yaml"
        source = explicit if kind == "explicit" else plugin_policy(tmp_path)
        plugin, _ = _plugin(tmp_path, mutate=(source, CHANGED_DURING_BASELINE))
        explicit.write_text(EXPLICIT)
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)
        args = ["--policy", str(explicit)] if kind == "explicit" else []
        before = {k: v for k, v in caller_state(plugin).files.items() if k != "clo/policy.yaml"}

        optimize_cli(plugin, SCRIPT, "--run-id", "run-s", *args)

        after = {k: v for k, v in caller_state(plugin).files.items() if k != "clo/policy.yaml"}
        assert after == before
        assert list((plugin.repo / ".clo-worktrees").glob("*")) == []


def plugin_policy(tmp_path: Path) -> Path:
    return tmp_path / "p" / "plugin-repo" / "clo" / "policy.yaml"


class TestEveryCandidateExecutionGetsTheSelectedBytes:
    """#105 R4. The same snapshot reaches every candidate execution, not only the baseline.

    The first candidate execution of ``exp-001`` rewrites the policy file it was handed and then
    fails, so the experiment repairs and executes again. Whatever the platform did to the file it
    was given, the next execution (and the next experiment) must still be handed the bytes the run
    selected, and the recorded baseline and the experiment commits must still hold them.
    """

    @pytest.mark.parametrize("kind", ["dirty-default", "explicit"])
    def test_a_policy_file_rewritten_by_the_platform_does_not_reach_a_later_execution(
        self, tmp_path: Path, kind: str
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=COMMITTED_ITERATIONS)
        workload = wl.install(
            plugin,
            tmp_path / "ledger.log",
            {"runner": {"exp:1": [wl.overwrite_policy(CHANGED_DURING_BASELINE)]}},
        )
        (plugin.repo / "clo" / "policy.yaml").write_text(DIRTY_DEFAULT)
        explicit = tmp_path / "explicit.yaml"
        explicit.write_text(EXPLICIT)
        selected, args, experiments = (
            (EXPLICIT, ["--policy", str(explicit)], ["exp-001"])
            if kind == "explicit"
            else (DIRTY_DEFAULT, [], ["exp-001", "exp-002"])
        )
        script = {"exp-001": [steps(0), steps(7)], "exp-002": [steps(6)]}

        done = optimize_cli(plugin, script, "--run-id", "run-c", *args)

        assert done.exit_code == 0, done.stderr
        assert [r["policy"] for r in workload.executions()] == [selected] * (len(experiments) + 1)
        assert _baseline_policy(plugin, "run-c") == selected
        records = get_experiment_log(experiment_branch("run-c"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == experiments
        for record in records:
            assert file_at(plugin, record.commit_sha, "clo/policy.yaml") + "\n" == selected
        source = explicit if kind == "explicit" else plugin.repo / "clo" / "policy.yaml"
        assert source.read_text() == selected

    def test_the_approved_edit_in_git_is_the_workload_the_final_execution_read(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=1)
        workload = wl.install(plugin, tmp_path / "ledger.log")

        done = optimize_cli(plugin, {"exp-001": [steps(0), steps(7)]}, "--run-id", "run-w")

        assert done.exit_code == 0, done.stderr
        (record,) = get_experiment_log(experiment_branch("run-w"), cwd=plugin.repo)
        final = workload.executions()[-1]
        assert final["sampler"] == file_at(plugin, record.commit_sha, "surfaces/sampler.yaml") + "\n"
