"""A failing platform call or evaluator shows its real bounded cause (strip-trust slice 2; R1, R2, R4).

``platform_call`` reports an exception as ``the <what> raised <Type>: <message>``. The built-in
evaluator adapter reports an exit status with its stderr and an unparseable reply with its cause.
The optimizer credential, when the caller knows it, is replaced by ``***`` before the text is cut.
Nothing else is masked.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.adapters.base_adapter import (
    RUNNER_STREAM_TRACE_LIMIT,
    BootstrapFailure,
    EvaluatorFailure,
    OutputClaimError,
    PlatformFailure,
    evaluate_checked,
    platform_call,
)
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.cli.app import app
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from tests.git_record_support import steps
from tests.platform_support import seed_recording_plugin
from tests.scripted_run import stderr_error

KEY = "sk-test-Qz9wK3mXv7"
MASK = "***"
LIMIT = RUNNER_STREAM_TRACE_LIMIT


def _raise(exc: BaseException) -> None:
    raise exc


class TestAPlatformCallReportsTheRealMessage:
    """R1: ``platform_call(failure, what, secret, call, *args)``; ``secret`` is the known
    credential value or ``None``."""

    @pytest.mark.parametrize(
        ("failure", "what"),
        [
            (PlatformFailure, "runner"),
            (EvaluatorFailure, "evaluator"),
            (BootstrapFailure, "bootstrap"),
        ],
    )
    def test_an_exception_is_reported_with_its_type_and_message(
        self, failure: type[PlatformFailure], what: str
    ) -> None:
        with pytest.raises(failure) as caught:
            platform_call(failure, what, None, _raise, ValueError("disk full"))

        assert type(caught.value) is failure
        assert str(caught.value) == f"the {what} raised ValueError: disk full"

    def test_a_long_message_is_bounded(self) -> None:
        with pytest.raises(PlatformFailure) as caught:
            platform_call(
                PlatformFailure, "runner", None, _raise, RuntimeError("m" * (LIMIT * 3) + "END")
            )

        assert "END" not in str(caught.value)
        assert "m" * (LIMIT + 1) not in str(caught.value)
        assert "m" * 100 in str(caught.value)

    def test_an_output_claim_and_a_platform_failure_without_the_credential_pass_through(
        self,
    ) -> None:
        claim = OutputClaimError("Output leaf already claimed: x")
        own = EvaluatorFailure("the evaluator service is unreachable")

        with pytest.raises(OutputClaimError) as claimed:
            platform_call(PlatformFailure, "runner", KEY, _raise, claim)
        with pytest.raises(EvaluatorFailure) as failed:
            platform_call(EvaluatorFailure, "evaluator", KEY, _raise, own)

        assert str(claimed.value) == "Output leaf already claimed: x"
        assert str(failed.value) == "the evaluator service is unreachable"


class TestTheKnownCredentialIsMasked:
    """R4: the credential value is replaced by ``***`` before the cut, in the raised exception's
    message and in a platform failure the adapter raised itself. Nothing else is masked."""

    def test_the_credential_in_an_exception_message_is_masked(self) -> None:
        with pytest.raises(PlatformFailure) as caught:
            platform_call(
                PlatformFailure, "runner", KEY, _raise, RuntimeError(f"auth {KEY} was refused")
            )

        assert str(caught.value) == f"the runner raised RuntimeError: auth {MASK} was refused"

    def test_a_credential_across_the_bound_is_masked_before_it_is_cut(self) -> None:
        text = "p" * (LIMIT - 7) + f" {KEY} tail"

        with pytest.raises(PlatformFailure) as caught:
            platform_call(PlatformFailure, "runner", KEY, _raise, RuntimeError(text))

        assert KEY[:6] not in str(caught.value)
        assert MASK in str(caught.value)

    def test_the_credential_in_a_platform_failure_the_adapter_raised_is_masked(self) -> None:
        with pytest.raises(EvaluatorFailure) as caught:
            platform_call(
                EvaluatorFailure, "evaluator", KEY, _raise, EvaluatorFailure(f"stderr: {KEY}")
            )

        assert KEY not in str(caught.value)
        assert str(caught.value) == f"stderr: {MASK}"

    @pytest.mark.parametrize("secret", [None, ""])
    def test_nothing_is_masked_without_a_known_credential(self, secret: str | None) -> None:
        with pytest.raises(PlatformFailure) as caught:
            platform_call(PlatformFailure, "runner", secret, _raise, RuntimeError("a b"))

        assert str(caught.value) == "the runner raised RuntimeError: a b"

    def test_text_that_only_looks_like_a_secret_is_left_alone(self) -> None:
        with pytest.raises(PlatformFailure) as caught:
            platform_call(
                PlatformFailure, "runner", KEY, _raise, RuntimeError("token sk-ant-other-1234")
            )

        assert "sk-ant-other-1234" in str(caught.value)


def _evaluator_plugin(tmp_path: Path, script: str) -> Path:
    (tmp_path / "clo").mkdir()
    (tmp_path / "clo" / "evaluator.py").write_text(script)
    return tmp_path


def _evaluate(plugin_dir: Path) -> object:
    config = ExecutionConfig(policy_path=plugin_dir / "policy.yaml", trace_dir=plugin_dir / "t")
    return evaluate_checked(
        CLISubprocessAdapter(),
        RunnerOutput(exit_code=0, stdout="{}"),
        plugin_dir,
        Manifest.model_construct(),
        config,
        None,
    )


class TestTheEvaluatorSubprocessReportsItsCause:
    """R2: an exit status comes with the bounded stderr; an unparseable reply with its cause."""

    def test_a_failing_evaluator_reports_its_status_and_stderr(self, tmp_path: Path) -> None:
        plugin = _evaluator_plugin(
            tmp_path, "import sys\nsys.stderr.write('bad config: no model path')\nsys.exit(3)\n"
        )

        with pytest.raises(EvaluatorFailure) as caught:
            _evaluate(plugin)

        assert "status 3" in str(caught.value)
        assert "bad config: no model path" in str(caught.value)

    def test_the_stderr_is_bounded(self, tmp_path: Path) -> None:
        plugin = _evaluator_plugin(
            tmp_path,
            f"import sys\nsys.stderr.write('e' * {LIMIT * 4} + 'END')\nsys.exit(1)\n",
        )

        with pytest.raises(EvaluatorFailure) as caught:
            _evaluate(plugin)

        assert "END" not in str(caught.value)
        assert "e" * (LIMIT + 1) not in str(caught.value)
        assert "e" * 100 in str(caught.value)

    def test_a_reply_that_is_not_json_reports_the_parse_cause(self, tmp_path: Path) -> None:
        plugin = _evaluator_plugin(tmp_path, "print('this is not an evaluation result')\n")

        with pytest.raises(EvaluatorFailure) as caught:
            _evaluate(plugin)

        assert "printed no valid evaluation result" in str(caught.value)
        assert "Expecting value" in str(caught.value)

    def test_a_json_reply_of_the_wrong_shape_reports_the_validation_cause(
        self, tmp_path: Path
    ) -> None:
        plugin = _evaluator_plugin(
            tmp_path, "import json\nprint(json.dumps({'aggregate_metrics': 'high'}))\n"
        )

        with pytest.raises(EvaluatorFailure) as caught:
            _evaluate(plugin)

        assert "printed no valid evaluation result" in str(caught.value)
        assert "aggregate_metrics" in str(caught.value)

    def test_a_long_parse_cause_is_bounded(self, tmp_path: Path) -> None:
        plugin = _evaluator_plugin(
            tmp_path,
            "import json\n"
            "print(json.dumps({'aggregate_metrics': {}, "
            f"'unusable_metrics': {{'k' * {LIMIT * 4}: 'bogus'}}}}))\n",
        )

        with pytest.raises(EvaluatorFailure) as caught:
            _evaluate(plugin)

        assert "printed no valid evaluation result" in str(caught.value)
        assert "unusable_metrics" in str(caught.value)
        assert "k" * (LIMIT + 1) not in str(caught.value)


class TestAStandaloneRunnerFailureNamesItsCause:
    """The ``RUN_FAILED`` error carries the runner's bounded exit status and stderr."""

    def test_the_run_failed_message_has_the_exit_code_and_stderr(self, tmp_path: Path) -> None:
        plugin, _ = seed_recording_plugin(tmp_path, secrets=())
        steps(0)(plugin.repo)

        done = CliRunner(mix_stderr=False).invoke(
            app, ["evaluate", "--plugin-dir", str(plugin.repo), "--output", "json"]
        )

        error = stderr_error(done)
        assert done.exit_code == 1
        assert error["code"] == "RUN_FAILED"
        assert "sampler steps must be positive" in str(error["message"])
        assert "exit_code: 1" in str(error["message"])
