"""The optimizer credential is masked before any cut in a bounded failure text (strip-trust 6).

Each case plays a credential that straddles the cut: the failing child writes a long diagnostic
whose last characters are the credential, so a cut made before masking would leave a readable
prefix of it. The credential is the value ``scripted_run`` gives the optimizer. No prefix of it
longer than the mask may remain in the failure shown, the log or a committed ``Cause:``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.adapters.base_adapter import RUNNER_STREAM_TRACE_LIMIT
from clo.cli.app import app
from clo.core.git_ops import get_experiment_log
from tests.git_helpers import add_and_commit
from tests.git_record_support import Plugin, experiment_branch, git, seed_plugin, steps
from tests.scripted_run import SYNTHETIC_KEY, optimize_api, optimize_cli, scripted_run, stderr_error

ADAPTER = "tests.fixtures.stream_first_adapter:StreamFirstAdapter"
HALTED = 2
LIMIT = RUNNER_STREAM_TRACE_LIMIT
MASK = "***"
EVALUATOR_STRADDLES, RUNNER_STRADDLES = 31, 32
CUSTOM_KEY_VARIABLE = "STANDALONE_OPTIMIZER_KEY"

DIAGNOSTIC = "DIAG-" + "p" * (LIMIT - 10 - len("DIAG-")) + SYNTHETIC_KEY
"""The credential starts ten characters before the 500-character cut."""

CHILD_PREAMBLE = f'''\
import os, sys
_steps = 0
for _line in open(os.path.join(sys.argv[sys.argv.index("--plugin-dir") + 1],
                               "surfaces", "sampler.yaml")):
    if _line.startswith("steps:"):
        _steps = int(_line.split(":")[1])
if _steps == {{trigger}}:
    sys.stderr.write({DIAGNOSTIC!r})
    sys.exit(1)
'''


def _with_failure(path: Path, trigger: int) -> None:
    path.write_text(CHILD_PREAMBLE.replace("{trigger}", str(trigger)) + path.read_text())


def _plugin(tmp_path: Path, *, platform: str | None = None) -> Plugin:
    plugin = seed_plugin(tmp_path / "p", max_iterations=2, max_abandoned=1)
    _with_failure(plugin.repo / "clo" / "evaluator.py", EVALUATOR_STRADDLES)
    _with_failure(plugin.repo / "clo" / "runner.py", RUNNER_STRADDLES)
    if platform is not None:
        manifest_path = plugin.repo / "clo" / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["platform"] = platform
        manifest_path.write_text(json.dumps(manifest))
    add_and_commit("failing children", cwd=plugin.repo)
    return plugin


def assert_no_readable_prefix(text: str) -> None:
    """No prefix of the credential longer than the mask is left in ``text``."""
    for length in range(len(MASK) + 1, len(SYNTHETIC_KEY) + 1):
        assert SYNTHETIC_KEY[:length] not in text, f"a {length}-character prefix remains"


class TestAnEvaluatorThatEchoesTheCredentialAcrossTheCut:
    def test_the_halt_message_and_the_log_hold_no_prefix_of_it(self, tmp_path: Path) -> None:
        plugin = _plugin(tmp_path)

        with scripted_run(plugin, {"exp-001": [steps(EVALUATOR_STRADDLES)]}):
            done = optimize_cli(plugin, "--run-id", "run-eval", "--output", "json")

        assert done.exit_code == HALTED
        message = str(stderr_error(done)["message"])
        assert "the evaluator exited with status 1: DIAG-" in message
        assert_no_readable_prefix(done.stderr + done.stdout)
        log = git("log", "--all", "--format=%B", cwd=plugin.repo)
        assert_no_readable_prefix(log)


class TestARunnerFailureDescriptionThatLeadsWithTheStream:
    def test_the_committed_cause_holds_no_prefix_of_the_credential(self, tmp_path: Path) -> None:
        plugin = _plugin(tmp_path, platform=ADAPTER)

        with scripted_run(plugin, {"exp-001": [steps(RUNNER_STRADDLES)]}):
            optimize_api(plugin, "run-runner")

        (marker,) = get_experiment_log(experiment_branch("run-runner"), cwd=plugin.repo)
        assert marker.abandon_reason == "repair_burnout"
        assert marker.abandon_cause.startswith("DIAG-")
        assert_no_readable_prefix(marker.abandon_cause)
        committed = git("show", "-s", "--format=%B", marker.commit_sha, cwd=plugin.repo)
        assert "Cause:" in committed
        assert_no_readable_prefix(committed)


class TestStandaloneEvaluateMasksTheCredentialThePolicyNames:
    def _standalone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, set_value: bool
    ) -> Plugin:
        plugin = _plugin(tmp_path)
        policy = plugin.repo / "clo" / "policy.yaml"
        section = f"optimizer:\n  api_key_env: {CUSTOM_KEY_VARIABLE}\n"
        policy.write_text(policy.read_text() + section)
        add_and_commit("name the credential variable", cwd=plugin.repo)
        if set_value:
            monkeypatch.setenv(CUSTOM_KEY_VARIABLE, SYNTHETIC_KEY)
        else:
            monkeypatch.delenv(CUSTOM_KEY_VARIABLE, raising=False)
        return plugin

    @pytest.mark.parametrize(
        ("trigger", "code"),
        [(RUNNER_STRADDLES, "RUN_FAILED"), (EVALUATOR_STRADDLES, "EVALUATOR_FAILED")],
    )
    def test_the_failure_shown_holds_no_prefix_of_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: int, code: str
    ) -> None:
        plugin = self._standalone(tmp_path, monkeypatch, set_value=True)
        sampler = plugin.repo / "surfaces" / "sampler.yaml"
        sampler.write_text(f"steps: {trigger}\n")
        add_and_commit("trigger the failure", cwd=plugin.repo)

        done = CliRunner(mix_stderr=False).invoke(
            app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        error = stderr_error(done)
        assert (done.exit_code, error["code"]) == (1, code)
        assert "DIAG-" in str(error["message"])
        assert_no_readable_prefix(done.stderr + done.stdout)

    def test_a_policy_whose_variable_is_unset_masks_nothing_and_still_reports(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        plugin = self._standalone(tmp_path, monkeypatch, set_value=False)
        (plugin.repo / "surfaces" / "sampler.yaml").write_text(f"steps: {RUNNER_STRADDLES}\n")
        add_and_commit("trigger the failure", cwd=plugin.repo)

        done = CliRunner(mix_stderr=False).invoke(
            app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        assert stderr_error(done)["code"] == "RUN_FAILED"
        assert DIAGNOSTIC[:60] in done.stderr
