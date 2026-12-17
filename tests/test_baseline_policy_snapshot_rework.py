"""Rework for slice 92 R1-R3: one byte capture at load time, and nothing written back through
a path the adapter was handed.

These cases add to ``test_baseline_policy_snapshot.py`` and leave its cases as they are.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.git_ops import get_experiment_log
from clo.core.plugin_context import PluginContext
from tests.git_record_support import (
    RUNNER,
    Plugin,
    experiment_branch,
    file_at,
    git,
    seed_plugin,
    steps,
)
from tests.run_start_support import commit_all, optimize_cli

ORIGINAL = (
    "# as loaded\n"
    "objective:\n  primary_metric: score\n  direction: maximize\n"
    "stop_conditions:\n  max_iterations: 2\n"
)
CHANGED_AFTER_LOAD = (
    "# changed after the load\n"
    "objective:\n  primary_metric: score\n  direction: maximize\n"
    "stop_conditions:\n  max_iterations: 9\n"
)
SENTINEL_TEXT = "operator file, must stay\n"

SCRIPT = {"exp-001": [steps(7)], "exp-002": [steps(6)], "exp-003": [steps(5)]}

SYMLINK_HOOK = """\
import argparse, json, os
from pathlib import Path

_p = argparse.ArgumentParser()
for _a in ("--plugin-dir", "--manifest", "--policy", "--trace-dir", "--output-dir"):
    _p.add_argument(_a, default=None)
_seen, _ = _p.parse_known_args()
if "-exp-" not in Path(_seen.plugin_dir).name:
    _policy = Path(_seen.policy)
    _text = _policy.read_text()
    _policy.unlink()
    os.symlink(@SENTINEL@, _policy)
    with open(@LOG@, "a") as _fh:
        _fh.write(json.dumps({"policy": _text}) + "\\n")

"""


def _baseline_policy(plugin: Plugin, run_id: str) -> str:
    baseline = git(
        "log", "-1", "--format=%H", "--grep=CLO-Baseline: measured", experiment_branch(run_id),
        cwd=plugin.repo,
    )
    return file_at(plugin, baseline, "clo/policy.yaml") + "\n"


class TestTheContextCarriesTheBytesItParsed:
    def test_load_keeps_the_bytes_even_if_the_file_changes_afterwards(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        policy_file = plugin.repo / "clo" / "policy.yaml"
        policy_file.write_text(ORIGINAL)

        ctx = PluginContext.load(plugin.repo)
        policy_file.write_text(CHANGED_AFTER_LOAD)

        assert ctx.policy_bytes == ORIGINAL.encode()
        assert ctx.policy is not None
        assert ctx.policy.stop_conditions.max_iterations == 2

    def test_load_keeps_the_bytes_of_an_explicit_file(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        explicit = tmp_path / "explicit.yaml"
        explicit.write_text(ORIGINAL)

        ctx = PluginContext.load(plugin.repo, explicit)

        assert ctx.policy_bytes == ORIGINAL.encode()

    def test_load_manifest_only_has_no_policy_bytes(self, tmp_path: Path) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)

        assert PluginContext.load_manifest_only(plugin.repo).policy_bytes is None


class TestAFileChangedBetweenLoadingAndTheBaseline:
    @pytest.mark.parametrize("kind", ["dirty-default", "explicit"])
    def test_runner_criteria_and_record_all_keep_the_loaded_bytes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        import clo.adapters.registry as registry

        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        log = tmp_path / "policy-seen.log"
        hook = (
            "import argparse, json\nfrom pathlib import Path\n"
            "_p = argparse.ArgumentParser()\n"
            "_p.add_argument('--plugin-dir')\n_p.add_argument('--policy')\n"
            "_s, _ = _p.parse_known_args()\n"
            "if '-exp-' not in Path(_s.plugin_dir).name:\n"
            f"    open({str(log)!r}, 'a').write(json.dumps(Path(_s.policy).read_text()) + '\\n')\n"
        )
        (plugin.repo / "clo" / "runner.py").write_text(hook + RUNNER)
        commit_all(plugin, "record the policy the runner receives")
        explicit = tmp_path / "explicit.yaml"
        source = explicit if kind == "explicit" else plugin.repo / "clo" / "policy.yaml"
        source.write_text(ORIGINAL)
        args = ["--policy", str(explicit)] if kind == "explicit" else []

        real_load_adapter = registry.load_adapter

        def load_then_change(*a: object, **k: object) -> object:
            # Runs after PluginContext.load has parsed the file and before the baseline.
            source.write_text(CHANGED_AFTER_LOAD)
            return real_load_adapter(*a, **k)  # type: ignore[arg-type]

        monkeypatch.setattr(registry, "load_adapter", load_then_change)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-l", *args)

        assert done.exit_code == 0, done.stderr
        assert log.read_text().splitlines() == [json.dumps(ORIGINAL)]
        assert _baseline_policy(plugin, "run-l") == ORIGINAL
        assert source.read_text() == CHANGED_AFTER_LOAD
        records = get_experiment_log(experiment_branch("run-l"), cwd=plugin.repo)
        assert [r.experiment_id for r in records] == ["exp-001", "exp-002"]


class TestARunnerCopyReplacedBySymlinkCannotReachAnOperatorFile:
    def test_the_sentinel_is_unchanged_and_the_record_is_the_loaded_bytes(
        self, tmp_path: Path
    ) -> None:
        plugin = seed_plugin(tmp_path / "p", max_iterations=3)
        sentinel = tmp_path / "sentinel.txt"
        sentinel.write_text(SENTINEL_TEXT)
        log = tmp_path / "policy-seen.log"
        hook = SYMLINK_HOOK.replace("@SENTINEL@", repr(str(sentinel))).replace(
            "@LOG@", repr(str(log))
        )
        (plugin.repo / "clo" / "runner.py").write_text(hook + RUNNER)
        commit_all(plugin, "replace the runner's policy copy with a symlink")
        (plugin.repo / "clo" / "policy.yaml").write_text(ORIGINAL)

        done = optimize_cli(plugin, SCRIPT, "--run-id", "run-y")

        assert done.exit_code == 0, done.stderr
        assert log.exists()
        assert sentinel.read_text() == SENTINEL_TEXT
        assert _baseline_policy(plugin, "run-y") == ORIGINAL
