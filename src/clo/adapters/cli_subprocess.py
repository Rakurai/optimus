"""Built-in concrete adapter for the two-script CLI-subprocess plugin contract.

:class:`CLISubprocessAdapter` runs plugins shaped like the layout ``clo scaffold`` generates:
a ``clo/runner.py`` that emits a :class:`~clo.models.evaluation.RunnerOutput` envelope and a
``clo/evaluator.py`` that scores it. Both are invoked as subprocesses.

The registry resolves to this adapter when ``manifest.platform`` is unset.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from clo.adapters.base_adapter import (
    BasePlatformAdapter,
    EvaluatorFailure,
    bounded_cause,
    claim_output_leaf,
    format_runner_stream,
)
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput, ValidationError
from clo.models.manifest import Manifest

_TIMEOUT_SECONDS = 300

_RUNTIME_NAMES = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TMPDIR",
    "TEMP",
    "TMP",
    "VIRTUAL_ENV",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
)
"""What a child needs to start and find its interpreter. Never a credential."""


def _runtime_environment() -> dict[str, str]:
    """The ordinary runtime variables of this process that a child needs to start."""
    return {n: os.environ[n] for n in _RUNTIME_NAMES if n in os.environ}


def _run_script(
    script: Path,
    args: list[str],
    *,
    plugin_dir: Path,
    env: Mapping[str, str],
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str] | None:
    """Run ``python <script> <args>`` in ``plugin_dir``; ``None`` when it times out.

    The child gets the ordinary runtime variables and ``env``, nothing else of this process's
    environment.
    """
    try:
        return subprocess.run(
            ["python", str(script), *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            cwd=plugin_dir,
            env={**_runtime_environment(), **env},
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None


class CLISubprocessAdapter(BasePlatformAdapter):
    """Two-script plugin contract: ``clo/runner.py`` + ``clo/evaluator.py``."""

    def has_comparable_output(self, output: RunnerOutput) -> bool:
        # CLI-subprocess shape: process exit code is the comparability signal.
        return output.exit_code == 0

    def describe_runner_output(self, output: RunnerOutput) -> str:
        # CLI-subprocess shape: surface the exit code alongside the streams.
        return (
            f"  exit_code: {output.exit_code}\n"
            f"  stdout: {format_runner_stream(output.stdout)}\n"
            f"  stderr: {format_runner_stream(output.stderr)}"
        )

    def scaffold_check(
        self,
        plugin_dir: Path,
        manifest: Manifest,
        env: Mapping[str, str],  # noqa: ARG002 -- this platform probes nothing
    ) -> list[ValidationError]:
        errors = [
            ValidationError(
                path=str(plugin_dir / rel),
                message=f"Plugin script not found: {rel}",
                category="adapter",
            )
            for rel in ("clo/runner.py", "clo/evaluator.py")
            if not (plugin_dir / rel).exists()
        ]

        if manifest.runtime is not None:
            entrypoint_cmd = manifest.runtime.entrypoint.split()
            if entrypoint_cmd:
                entrypoint_file = entrypoint_cmd[-1]
                entrypoint_path = plugin_dir / entrypoint_file
                if not entrypoint_path.exists():
                    errors.append(
                        ValidationError(
                            path=str(entrypoint_path),
                            message=f"Entrypoint not found: {entrypoint_file}",
                            category="adapter",
                        )
                    )

        return errors

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:  # noqa: ARG002 -- PlatformAdapter signature
        runner_path = plugin_dir / "clo" / "runner.py"
        if not runner_path.exists():
            return RunnerOutput(exit_code=1, stderr="runner.py not found")

        config.trace_dir.mkdir(parents=True, exist_ok=True)
        args = [
            "--plugin-dir",
            str(plugin_dir),
            "--manifest",
            str(plugin_dir / "clo" / "manifest.json"),
            "--policy",
            str(config.policy_path),
            "--trace-dir",
            str(config.trace_dir),
        ]
        leaf = claim_output_leaf(config)
        if leaf is not None:
            args += ["--output-dir", str(leaf)]

        result = _run_script(runner_path, args, plugin_dir=plugin_dir, env=config.env)
        if result is None:
            return RunnerOutput(
                exit_code=1, stderr=f"runner.py timed out after {_TIMEOUT_SECONDS}s"
            )
        return RunnerOutput(
            exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr
        )

    def evaluate(
        self,
        output: RunnerOutput,
        plugin_dir: Path,
        manifest: Manifest,  # noqa: ARG002 -- required by PlatformAdapter Protocol
        config: ExecutionConfig,
    ) -> EvaluationResult:
        """Score ``output`` with ``clo/evaluator.py``, which reads the runner's stdout.

        A missing evaluator, a timeout, a nonzero exit or a reply that is not an
        :class:`EvaluationResult` raises :class:`EvaluatorFailure`. A valid reply is returned as
        it is, an unusable metric included.
        """
        evaluator_path = plugin_dir / "clo" / "evaluator.py"
        if not evaluator_path.exists():
            raise EvaluatorFailure("the evaluator script is missing")

        result = _run_script(
            evaluator_path,
            ["--plugin-dir", str(plugin_dir), "--manifest", str(plugin_dir / "clo" / "manifest.json")],
            plugin_dir=plugin_dir,
            env=config.env,
            stdin=output.stdout,
        )
        if result is None:
            raise EvaluatorFailure(f"the evaluator timed out after {_TIMEOUT_SECONDS}s")
        if result.returncode != 0:
            stderr = bounded_cause(result.stderr, None)
            raise EvaluatorFailure(
                f"the evaluator exited with status {result.returncode}: {stderr}"
            )
        try:
            return EvaluationResult.model_validate(json.loads(result.stdout))
        except ValueError as exc:
            cause = bounded_cause(str(exc), None)
            raise EvaluatorFailure(
                f"the evaluator printed no valid evaluation result: {cause}"
            ) from None
